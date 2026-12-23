"""Name normalisation shared by all feeds."""
from __future__ import annotations

import re
import unicodedata

_DROP = {"team", "esports", "esport", "gaming", "clan", "the", "club"}
# Same organisation, spelled in ways no rule can bridge. Learned aliases live in the database instead.
MANUAL = {
    "nip": "ninjasinpyjamas", "navi": "natusvincere", "navijunior": "natusvincerejunior",
    "vp": "virtuspro", "eternalfire": "eternalfire", "tyloo": "tyloo", "lynnvision": "lynnvision",
}


def team_key(name: str) -> str:
    text = unicodedata.normalize("NFKD", name)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower().replace("e-sports", "esports")
    tokens = [re.sub(r"[^\w]", "", t) for t in re.split(r"[\s\-_/]+", text)]
    tokens = [t for t in tokens if t]
    kept = [t for t in tokens if t not in _DROP] or tokens
    key = "".join(kept).replace("_", "")
    return MANUAL.get(key, key) or text.strip()


def player_key(nick: str) -> str:
    key = re.sub(r"\s+", "", unicodedata.normalize("NFKC", nick)).casefold()
    return key.rstrip("-_") or key


_PLAYER = re.compile(r"^(?P<nick>.+?)\s*\((?P<real>[^()]*)\)\s*(?:,\s*(?P<cc>[A-Z]{2}))?$")


def split_player(label: str) -> tuple[str, str | None, str | None]:
    """'npl (Andrii Kukharskyi), UA' -> ('npl', 'Andrii Kukharskyi', 'UA')"""
    m = _PLAYER.match(label.strip())
    if not m:
        return re.sub(r",\s*[A-Z]{2}$", "", label.strip()), None, None
    return m["nick"].strip(), (m["real"].strip() or None), m["cc"]


MAPS = {"ancient", "anubis", "cache", "dust2", "inferno", "mirage", "nuke", "overpass", "train", "vertigo"}


def map_name(name) -> str | None:
    if not isinstance(name, str):
        return None
    key = name.lower().replace("de_", "").replace(" ", "")
    return key.capitalize() if key in MAPS else None
