"""Reading and writing the unified database."""
from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, timedelta

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.orm import Session

from . import db
from .merge import Aliases, Merged, content_hash
from .names import player_key
from .records import MapResult, PlayerLine
from .sources.polymarket import FeedMatch

log = logging.getLogger(__name__)

SOURCES = {
    "polymarket": ("Polymarket public API", "https://docs.polymarket.com", "Public API, keyless",
                   "Live schedule, status, map scores and results. Prices are shown next to the model, never used as a model input."),
    "pandascore": ("PandaScore", "https://developers.pandascore.co", "Free plan, API token required; credit \"Source: PandaScore\"",
                   "Optional second schedule and results feed, with current rosters and team logos."),
    "kaggle_history": ("CS2 Professional Esports Matches (ektarr, Kaggle)",
                       "https://www.kaggle.com/datasets/ektarr/counter-strike-pro-matches", "CC BY-SA 4.0",
                       "Match, map, lineup and per-player history since October 2023."),
    "kaggle_veto": ("CS2 map veto data (griffindesroches, Kaggle)",
                    "https://www.kaggle.com/datasets/griffindesroches/comprhensive-pro-cs2-hltv-map-veto-data", "MIT",
                    "Map picks, LAN or online, and map scores for best-of-three matches."),
    "valve_vrs": ("Valve Regional Standings", "https://github.com/ValveSoftware/counter-strike_regional_standings",
                  "Published by Valve, no explicit licence", "Official ranking, points, rosters and per-roster match lists."),
}


def ensure_sources(s: Session) -> None:
    have = set(s.scalars(select(db.Source.name)))
    for name, (title, url, licence, role) in SOURCES.items():
        if name not in have:
            s.add(db.Source(name=name, title=title, url=url, licence=licence, role=role))
    s.flush()


def mark_source(s: Session, name: str, *, status: str, as_of: datetime | None = None, version: str | None = None,
                rows: int | None = None, error: str | None = None) -> None:
    src = s.get(db.Source, name)
    src.status, src.last_checked_at, src.error = status, db.utcnow(), error
    if status == "ok":
        src.last_success_at = src.last_checked_at
        src.data_as_of, src.version, src.rows = as_of or src.data_as_of, version or src.version, rows if rows is not None else src.rows


def load_aliases(s: Session) -> Aliases:
    return Aliases({a.alias_key: a.team_key for a in s.scalars(select(db.TeamAlias))})


def save_aliases(s: Session, aliases: Aliases) -> None:
    s.execute(delete(db.TeamAlias))
    rows = [{"alias_key": k, "team_key": v, "method": aliases.info.get(k, ("manual", 0))[0], "votes": aliases.info.get(k, ("", 0))[1]}
            for k, v in aliases.table.items()]
    if rows:
        s.execute(insert(db.TeamAlias), rows)


# ---- history --------------------------------------------------------------------------------------------------------

def _chunks(rows: list, size: int = 2000):
    for i in range(0, len(rows), size):
        yield rows[i:i + size]


def sync_history(s: Session, matches: list[Merged], rankings: list[dict]) -> dict:
    """Make the match tables equal to `matches`, touching only rows that changed."""
    existing = {uid: (mid, h) for uid, mid, h in s.execute(select(db.Match.uid, db.Match.id, db.Match.content_hash))}
    if existing and len(matches) < 0.9 * len(existing):
        raise RuntimeError(f"refusing to shrink history from {len(existing)} to {len(matches)} matches; an upstream feed looks broken")

    names: dict[str, str] = {}
    for m in matches:  # chronological, so the latest spelling wins
        names[m.key_a], names[m.key_b] = m.name_a, m.name_b
    for r in rankings:
        names[r["key"]] = r["team"]
    team_ids = _ensure(s, db.Team, names, lambda k: {"key": k, "name": names[k][:120]})
    for t in s.scalars(select(db.Team)):
        if t.key in names and t.name != names[t.key]:
            t.name = names[t.key][:120]

    people: dict[str, tuple] = {}
    for m in matches:
        for p in m.players:
            key = player_key(p.nick)
            old = people.get(key, (None, None, None))
            people[key] = (p.nick, p.real_name or old[1], p.country or old[2])
    player_ids = _ensure(s, db.Player, people, lambda k: {"key": k[:80], "nick": people[k][0][:80], "real_name": people[k][1],
                                                         "country": people[k][2]})

    wanted = {m.uid: m for m in matches}
    hashes = {uid: content_hash(m) for uid, m in wanted.items()}
    stale = [mid for uid, (mid, h) in existing.items() if hashes.get(uid) != h]
    for part in _chunks(stale, 500):
        for table in (db.MatchMap, db.MatchPlayer):
            s.execute(delete(table).where(table.match_id.in_(part)))
        s.execute(delete(db.Match).where(db.Match.id.in_(part)))
    fresh = [m for uid, m in wanted.items() if uid not in existing or existing[uid][1] != hashes[uid]]
    for part in _chunks(fresh):
        s.execute(insert(db.Match), [{
            "uid": m.uid, "content_hash": hashes[m.uid], "team_a_id": team_ids[m.key_a], "team_b_id": team_ids[m.key_b],
            "start_ts": m.ts, "ts_precision": "time" if m.precise else "date", "available_ts": m.available_ts,
            "event": m.event and m.event[:200], "stage": m.stage and m.stage[:200], "tier": m.tier, "best_of": m.best_of,
            "lan": m.lan, "score_a": m.score_a, "score_b": m.score_b, "winner": m.winner, "roster_a": m.roster_a,
            "roster_b": m.roster_b, "sources": [f"{k}:{v}" for k, v in m.ids.items()]} for m in part])
    ids = dict(s.execute(select(db.Match.uid, db.Match.id)).all())
    maps = [{"match_id": ids[m.uid], "map_no": x.no, "map_name": x.name, "rounds_a": x.rounds_a, "rounds_b": x.rounds_b,
             "winner": x.winner, "picker": x.picker} for m in fresh for x in m.maps]
    lines = {}
    for m in fresh:
        for p in m.players:
            lines[(ids[m.uid], player_ids[player_key(p.nick)])] = {
                "match_id": ids[m.uid], "player_id": player_ids[player_key(p.nick)], "side": p.side, "kills": p.kills,
                "deaths": p.deaths, "assists": p.assists, "adr": p.adr, "kast": p.kast, "rounds": p.rounds}
    for table, rows in ((db.MatchMap, maps), (db.MatchPlayer, list(lines.values()))):
        for part in _chunks(rows):
            s.execute(insert(table), part)

    s.execute(delete(db.VrsRanking))
    ranked: dict[tuple, dict] = {}
    for r in rankings:  # an organisation can appear twice; keep its best-ranked roster
        k = (r["date"], team_ids[r["key"]])
        if k not in ranked or r["rank"] < ranked[k]["rank"]:
            ranked[k] = {"snapshot_date": r["date"], "team_id": k[1], "rank": r["rank"], "points": r["points"], "roster": r["roster"]}
    for part in _chunks(list(ranked.values())):
        s.execute(insert(db.VrsRanking), part)
    _sync_roster_changes(s, matches, team_ids)
    return {"matches": len(matches), "written": len(fresh), "removed": len(stale)}


def _ensure(s: Session, table, wanted, make) -> dict[str, int]:
    have = dict(s.execute(select(table.key, table.id)).all())
    new = [make(k) for k in wanted if k not in have]
    for part in _chunks(new):
        s.execute(insert(table), part)
    return dict(s.execute(select(table.key, table.id)).all()) if new else have


def roster_moves(matches: list[Merged], since: datetime) -> list[dict]:
    """Lineup changes seen in consecutive published lineups of the same team."""
    last: dict[str, dict[str, str]] = {}
    out = []
    for m in matches:
        for key, roster in ((m.key_a, m.roster_a), (m.key_b, m.roster_b)):
            if not roster or len(roster) != 5:
                continue
            now = {player_key(n): n for n in roster}
            before = last.get(key)
            if before and before.keys() != now.keys() and len(before.keys() & now.keys()) >= 2 and m.ts >= since:
                out.append({"key": key, "ts": m.ts, "in": [now[k] for k in now.keys() - before.keys()],
                            "out": [before[k] for k in before.keys() - now.keys()]})
            last[key] = now
    return out


def _sync_roster_changes(s: Session, matches: list[Merged], team_ids: dict[str, int]) -> None:
    now = db.utcnow()
    have = set(s.execute(select(db.RosterChange.team_id, db.RosterChange.effective_ts)).all())
    rows = {}
    for c in roster_moves(matches, now - timedelta(days=180)):
        k = (team_ids[c["key"]], c["ts"])
        if k not in have:
            rows[k] = {"team_id": k[0], "effective_ts": k[1], "detected_at": now, "players_in": sorted(c["in"]), "players_out": sorted(c["out"])}
    if rows:
        s.execute(insert(db.RosterChange), list(rows.values()))


def load_history(s: Session) -> tuple[list[Merged], list[dict]]:
    teams = {i: (k, n) for i, k, n in s.execute(select(db.Team.id, db.Team.key, db.Team.name))}
    maps, lines = defaultdict(list), defaultdict(list)
    for r in s.execute(select(db.MatchMap.match_id, db.MatchMap.map_no, db.MatchMap.map_name, db.MatchMap.rounds_a, db.MatchMap.rounds_b,
                              db.MatchMap.winner, db.MatchMap.picker).order_by(db.MatchMap.match_id, db.MatchMap.map_no)):
        maps[r[0]].append(MapResult(*r[1:]))
    q = select(db.MatchPlayer.match_id, db.MatchPlayer.side, db.Player.nick, db.MatchPlayer.kills, db.MatchPlayer.deaths, db.MatchPlayer.assists,
               db.MatchPlayer.adr, db.MatchPlayer.kast, db.MatchPlayer.rounds).join(db.Player, db.Player.id == db.MatchPlayer.player_id)
    for r in s.execute(q):
        lines[r[0]].append(PlayerLine(r[1], r[2], None, None, *r[3:]))
    M = db.Match
    out = []
    for r in s.execute(select(M.id, M.team_a_id, M.team_b_id, M.start_ts, M.ts_precision, M.winner, M.best_of, M.score_a, M.score_b, M.event,
                              M.stage, M.tier, M.lan, M.roster_a, M.roster_b, M.sources).order_by(M.start_ts, M.uid)):
        (ka, na), (kb, nb) = teams[r[1]], teams[r[2]]
        out.append(Merged(ka, kb, na, nb, r[3], r[4] == "time", r[5], *r[6:15], maps.get(r[0], []), lines.get(r[0], []),
                          dict(x.split(":", 1) for x in r[15])))
    ranks = [{"date": d, "key": teams[t][0], "rank": k, "points": p, "roster": ro} for d, t, k, p, ro in
             s.execute(select(db.VrsRanking.snapshot_date, db.VrsRanking.team_id, db.VrsRanking.rank, db.VrsRanking.points, db.VrsRanking.roster))]
    return out, ranks


# ---- fixtures -------------------------------------------------------------------------------------------------------

_FIELDS = ("start_ts", "original_start_ts", "best_of", "event", "stage", "tier", "status", "score_a", "score_b", "map_scores", "winner",
           "roster_a", "roster_b")
FINAL = {"finished", "cancelled"}


def upsert_fixtures(s: Session, feed: list[FeedMatch], aliases: Aliases) -> dict:
    now, stats = db.utcnow(), defaultdict(int)
    known = {}
    for part in _chunks([f.uid for f in feed], 500):
        known |= {f.uid: f for f in s.scalars(select(db.Fixture).where(db.Fixture.uid.in_(part)))}
    for f in feed:
        row = known.get(f.uid)
        ka, kb = aliases.resolve(f.team_a), aliases.resolve(f.team_b)
        if row is None:
            s.add(db.Fixture(uid=f.uid, source=f.source, team_a_name=f.team_a, team_b_name=f.team_b, team_a_key=ka, team_b_key=kb,
                             logo_a=f.logo_a, logo_b=f.logo_b, market_prob_a=f.market_prob_a, first_seen_at=now, last_seen_at=now,
                             updated_at=now, **{k: getattr(f, k) for k in _FIELDS}))
            stats["new"] += 1
            continue
        row.last_seen_at, row.team_a_key, row.team_b_key = now, ka, kb
        row.logo_a, row.logo_b = f.logo_a or row.logo_a, f.logo_b or row.logo_b
        if f.market_prob_a is not None:
            row.market_prob_a = f.market_prob_a
        if row.status in FINAL and f.status not in FINAL:
            continue  # a settled match never reopens because of a flickering feed
        changed = [k for k in _FIELDS if getattr(row, k) != getattr(f, k) and not (k.startswith("roster") and getattr(f, k) is None)]
        if (row.team_a_name, row.team_b_name) != (f.team_a, f.team_b):
            changed.append("teams")
            row.team_a_name, row.team_b_name = f.team_a, f.team_b
        for k in changed:
            if k != "teams":
                setattr(row, k, getattr(f, k))
        if changed:
            row.updated_at = now
            stats["changed"] += 1
            stats["rescheduled"] += "start_ts" in changed
    s.flush()
    quotes = {f.uid: f.quote for f in feed if f.quote and f.start_ts > now}
    for part in _chunks(list(quotes), 500):
        for i, uid in s.execute(select(db.Fixture.id, db.Fixture.uid).where(db.Fixture.uid.in_(part), db.Fixture.status == "scheduled")).all():
            s.merge(db.Quote(fixture_id=i, quoted_at=now, **asdict(quotes[uid])))
            stats["quotes"] += 1
    s.flush()
    return dict(stats)


def expire_fixtures(s: Session) -> int:
    """Matches the feed stopped reporting: overdue ones become postponed, then unknown. Never guessed as played."""
    now, n = db.utcnow(), 0
    rows = s.scalars(select(db.Fixture).where(db.Fixture.status.in_(("scheduled", "live", "postponed")),
                                              db.Fixture.start_ts < now - timedelta(hours=10)))
    for f in rows:
        status = "unknown" if f.start_ts < now - timedelta(days=3) else "postponed"
        if f.status != status:
            f.status, f.updated_at, n = status, now, n + 1
    return n


def rekey_fixtures(s: Session, aliases: Aliases) -> int:
    changed = 0
    for i, na, nb, ka, kb in s.execute(select(db.Fixture.id, db.Fixture.team_a_name, db.Fixture.team_b_name, db.Fixture.team_a_key,
                                              db.Fixture.team_b_key)).all():
        ra, rb = aliases.resolve(na), aliases.resolve(nb)
        if (ra, rb) != (ka, kb):
            s.execute(update(db.Fixture).where(db.Fixture.id == i).values(team_a_key=ra, team_b_key=rb))
            changed += 1
    return changed


def history_as_of(s: Session) -> datetime | None:
    return s.scalar(select(func.max(db.Match.available_ts)))


