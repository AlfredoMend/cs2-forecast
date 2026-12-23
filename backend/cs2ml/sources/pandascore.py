"""Optional schedule and results feed. Needs a free PandaScore token (CS2_PANDASCORE_TOKEN)."""
from __future__ import annotations

from datetime import datetime

from ..http import Http, SourceError
from .polymarket import FeedMatch, _ts

BASE = "https://api.pandascore.co/csgo"
STATUS = {"not_started": "scheduled", "running": "live", "finished": "finished", "canceled": "cancelled", "postponed": "postponed"}
TIER = {"s": 1, "a": 2, "b": 3, "c": 4, "d": 5}


def parse_match(m: dict) -> FeedMatch | None:
    teams = [o.get("opponent") or {} for o in m.get("opponents") or []]
    start = _ts(m.get("begin_at") or m.get("scheduled_at"))
    if len(teams) != 2 or not start or not all(t.get("name") for t in teams):
        return None  # opponents still to be decided
    status = STATUS.get(m.get("status"), "unknown")
    score = {r.get("team_id"): r.get("score") for r in m.get("results") or []}
    a, b = teams
    winner = None
    if status == "finished":
        winner = {a.get("id"): 0, b.get("id"): 1}.get(m.get("winner_id"))
        if winner is None or m.get("forfeit"):
            status, winner = "unknown", None  # forfeits say nothing about playing strength
    league, serie, stage = m.get("league") or {}, m.get("serie") or {}, m.get("tournament") or {}
    event = " ".join(x for x in (league.get("name"), serie.get("full_name")) if x) or None
    bo = m.get("number_of_games")
    return FeedMatch(uid=f"ps:{m['id']}", source="pandascore", team_a=a["name"], team_b=b["name"], start_ts=start,
                     best_of=bo if bo in (1, 3, 5) else None, status=status, original_start_ts=_ts(m.get("original_scheduled_at")),
                     logo_a=a.get("image_url"), logo_b=b.get("image_url"), event=event, stage=stage.get("name"),
                     tier=TIER.get(str(stage.get("tier") or "").lower()), score_a=score.get(a.get("id")), score_b=score.get(b.get("id")),
                     winner=winner)


def fetch(http: Http, token: str, start: datetime, end: datetime) -> list[FeedMatch]:
    window = f"{start:%Y-%m-%dT%H:%M:%SZ},{end:%Y-%m-%dT%H:%M:%SZ}"
    out: dict[str, FeedMatch] = {}
    for page in range(1, 21):
        rows = http.json(f"{BASE}/matches", params={"range[begin_at]": window, "per_page": 100, "page": page, "sort": "begin_at"},
                         headers={"Authorization": f"Bearer {token}"})
        if not isinstance(rows, list):
            raise SourceError("PandaScore answered with an unexpected layout")
        for r in rows:
            if f := parse_match(r):
                out[f.uid] = f
        if len(rows) < 100:
            break
    return list(out.values())


