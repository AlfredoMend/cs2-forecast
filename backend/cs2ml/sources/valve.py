"""Valve Regional Standings: official rankings, rosters and per-roster match lists (GitHub repository)."""
from __future__ import annotations

import hashlib
import json
import re
import tarfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from ..config import settings
from ..http import Http, SourceError
from ..names import player_key, team_key
from ..records import RawMatch

REPO = "ValveSoftware/counter-strike_regional_standings"
_ROW = re.compile(r"^\|\s*\d+\s*\|\s*(\d+)\s*\|\s*(\d{4}-\d\d-\d\d)\s*\|\s*(.*?)\s*\|\s*([WL])\s*\|(.*)\|\s*$")
_RANK = re.compile(r"^\|\s*(\d+)\s*\|\s*(-?[\d.]+)\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|")
_DETAIL = re.compile(r"live/\d{4}/details/(\d{4}_\d\d_\d\d)/[^/]+\.md$")
_GLOBAL = re.compile(r"live/\d{4}/standings_global_(\d{4}_\d\d_\d\d)\.md$")


def fetch(http: Http) -> dict:
    head = http.json(f"https://api.github.com/repos/{REPO}/commits/main")
    sha = head["sha"]
    updated = datetime.fromisoformat(head["commit"]["committer"]["date"].replace("Z", "+00:00"))
    dest = settings.raw_dir / "valve_standings.tar.gz"
    stamp = dest.with_name("valve_standings.json")
    have = json.loads(stamp.read_text()) if stamp.exists() and dest.exists() else {}
    changed = have.get("sha") != sha
    if changed:
        http.download(f"https://codeload.github.com/{REPO}/tar.gz/{sha}", dest)
        stamp.write_text(json.dumps({"sha": sha}))
    return {"path": dest, "version": sha[:12], "changed": changed, "updated": updated}


def _date(text: str) -> datetime:
    return datetime.strptime(text.replace("_", "-"), "%Y-%m-%d").replace(tzinfo=timezone.utc)


def _roster(cell: str) -> list[str]:
    return [p.strip() for p in cell.split(",") if p.strip()]


def parse(path: Path) -> tuple[list[RawMatch], list[dict]]:
    """Returns (matches, rankings). The archive is read in memory; nothing is extracted to disk."""
    details: dict[str, list[tuple[str, str]]] = defaultdict(list)
    rankings: list[dict] = []
    with tarfile.open(path, "r|gz") as tar:
        for member in tar:
            if not member.isfile():
                continue
            if m := _GLOBAL.search(member.name):
                for line in tar.extractfile(member).read().decode("utf-8").splitlines():
                    if (r := _RANK.match(line)) and r[1].isdigit():
                        rankings.append({"date": _date(m[1]), "rank": int(r[1]), "points": float(r[2]), "team": r[3],
                                         "roster": _roster(r[4])})
            elif m := _DETAIL.search(member.name):
                details[m[1]].append((member.name, tar.extractfile(member).read().decode("utf-8")))
    if not details or not rankings:
        raise SourceError("Valve standings layout changed: no standings files recognised")

    best: dict[tuple, RawMatch] = {}
    alias: dict[tuple, tuple] = {}
    for snap in sorted(details):
        sides: dict[tuple[str, str], list[tuple[str, str, str, str]]] = defaultdict(list)
        for _, body in details[snap]:
            team = None
            for line in body.splitlines():
                if team is None and line.startswith("Team Name:"):
                    team = line[len("Team Name:"):].replace("<br />", "").strip()
                elif team and (r := _ROW.match(line)):
                    roster = r[5].rsplit("|", 1)[-1].strip()
                    sides[(r[2], r[1])].append((team, r[3], r[4], roster))
        seen: Counter = Counter()
        for (day, mid), rows in sorted(sides.items(), key=lambda kv: (kv[0][0], int(kv[0][1]))):
            if len(rows) > 2 or (len(rows) == 2 and {rows[0][2], rows[1][2]} != {"W", "L"}):
                continue
            keys = []
            for team, opp, wl, roster in rows:
                base = (day, ",".join(sorted(map(player_key, _roster(roster)))), team_key(opp), wl)
                seen[base] += 1  # the same pair can meet twice in a day
                keys.append((*base, seen[base]))
            known = next((alias[k] for k in keys if k in alias), None)
            if known and (len(rows) == 1 or best[known].roster_b):
                for k in keys:
                    alias.setdefault(k, known)
                continue
            # Files are ordered by a later ranking, so "first row = team A" would leak who turned out stronger.
            rows = sorted(rows, key=lambda r: hashlib.md5(f"{day}{r[3]}".encode()).digest())
            team, opp, wl, roster = rows[0]
            other = rows[1] if len(rows) == 2 else None
            match = RawMatch("valve_vrs", f"{snap}:{mid}", _date(day), False, team, other[0] if other else opp,
                             0 if wl == "W" else 1, roster_a=_roster(roster), roster_b=_roster(other[3]) if other else None)
            key = known or keys[0]
            best[key] = match
            for k in keys:
                alias[k] = key
    return list(best.values()), rankings
