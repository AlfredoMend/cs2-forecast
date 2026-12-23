#!/usr/bin/env bash
# Keeps the database between GitHub Actions runs as a compressed asset of a draft release (visible to repository writers only).
# Usage: scripts/state.sh restore | save
set -euo pipefail

TAG=cs2-state
DB="${CS2_DATA_DIR:-data}/cs2.sqlite"
KEEP=5
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

assets() { gh release view "$TAG" --json assets -q '.assets[].name' | { grep '^cs2-.*\.sqlite\.gz$' || true; } | sort; }

case "${1:-}" in
restore)
  # A failing API call stops the run here. It must never look like "no database yet", or an empty one would replace the real one.
  releases=$(gh release list --limit 100 --json tagName -q '.[].tagName')
  if ! grep -qx "$TAG" <<<"$releases"; then
    echo "First run: starting with an empty database."
    exit 0
  fi
  latest=$(assets | tail -1)
  if [[ -z "$latest" ]]; then
    echo "The state release exists but holds no database. Refusing to start over; delete the release '$TAG' to do that on purpose." >&2
    exit 1
  fi
  gh release download "$TAG" --pattern "$latest" --dir "$tmp"
  mkdir -p "$(dirname "$DB")"
  gunzip -c "$tmp/$latest" >"$DB"
  [[ "$(sqlite3 "$DB" 'PRAGMA integrity_check')" == ok ]] || { echo "Restored database is damaged: $latest" >&2; exit 1; }
  echo "Restored $latest with $(sqlite3 "$DB" 'SELECT count(*) FROM predictions') predictions."
  ;;
save)
  name="cs2-$(date -u +%Y%m%dT%H%M%SZ).sqlite.gz"
  sqlite3 "$DB" "VACUUM INTO '$tmp/copy.sqlite'"
  gzip -c "$tmp/copy.sqlite" >"$tmp/$name"
  releases=$(gh release list --limit 100 --json tagName -q '.[].tagName')
  grep -qx "$TAG" <<<"$releases" || gh release create "$TAG" --draft --title "Database state" --notes "Written by the update workflow. Do not delete: it holds the prediction record."
  gh release upload "$TAG" "$tmp/$name"
  # Older copies go only after the new one is safely stored.
  assets | sort -r | tail -n +$((KEEP + 1)) | while read -r old; do gh release delete-asset "$TAG" "$old" --yes; done
  echo "Saved $name"
  ;;
*)
  echo "usage: $0 restore|save" >&2
  exit 2
  ;;
esac
