"""Merge raw matches from all feeds into one history, learning team aliases from evidence rather than guessing."""
from __future__ import annotations

import bisect
import hashlib
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone

from .names import MANUAL, player_key, team_key
from .records import MapResult, PlayerLine, RawMatch

DAY = timedelta(days=1)
# Time after the scheduled start before a result may be used. Generous on purpose: it guards against leakage.
DURATION = {1: timedelta(hours=1, minutes=30), 3: timedelta(hours=4), 5: timedelta(hours=6, minutes=30), None: timedelta(hours=4)}
EXHIBITION = re.compile(r"streamer|show\s?match|charity|all[- ]star|legends cup", re.I)  # not professional competition
ATTACH_ONLY = {"kaggle_veto"}  # has no dates of its own, so it may enrich a match but never create one
# Valve dates follow US time: matches played 00:00-04:59 UTC carry the previous day's date. A match dated D can therefore
# start as late as 05:00 UTC on D+1 and finish around 09:00.
DATE_ONLY_LAG = timedelta(hours=34)
FEEDS = ("kaggle_history", "polymarket", "pandascore")  # these report a match on their own, soon after it was played
FIRST_VALVE = datetime(2024, 8, 6, tzinfo=timezone.utc)  # oldest snapshot in the archive; it lists many months at once


@dataclass(slots=True)
class Merged:
    key_a: str
    key_b: str
    name_a: str
    name_b: str
    ts: datetime
    precise: bool
    winner: int
    best_of: int | None = None
    score_a: int | None = None
    score_b: int | None = None
    event: str | None = None
    stage: str | None = None
    tier: int | None = None
    lan: bool | None = None
    roster_a: list[str] | None = None
    roster_b: list[str] | None = None
    maps: list[MapResult] = field(default_factory=list)
    players: list[PlayerLine] = field(default_factory=list)
    ids: dict[str, str] = field(default_factory=dict)

    @property
    def valve_listed(self) -> datetime | None:
        """When Valve published this match, or None if it never did or the archive does not go back far enough to tell.

        Valve lists a match only once one of its teams is ranked, often weeks later, and being ranked depends on later
        results. Using a listing before its real date would therefore leak the future.
        """
        if "valve_vrs" not in self.ids:
            return None
        day = datetime.strptime(self.ids["valve_vrs"].split(":")[0], "%Y_%m_%d").replace(tzinfo=timezone.utc)
        return day + DAY if day > FIRST_VALVE else None

    @property
    def available_ts(self) -> datetime:
        done = self.ts + (DURATION.get(self.best_of, DURATION[3]) if self.precise else DATE_ONLY_LAG)
        listed = None if any(k in self.ids for k in FEEDS) else self.valve_listed
        return max(done, listed) if listed else done

    @property
    def uid(self) -> str:
        for src in FEEDS:
            if src in self.ids:
                return f"{src}:{self.ids[src]}"
        return "vrs:" + self.ids["valve_vrs"]


class Aliases:
    def __init__(self, table: dict[str, str] | None = None):
        self.table = dict(table or {})
        self.info: dict[str, tuple[str, int]] = {}

    def resolve(self, name: str) -> str:
        key = team_key(name)
        for _ in range(4):
            if key not in self.table:
                break
            key = self.table[key]
        return key

    def learn(self, votes: dict[str, Counter], method: str, min_votes: int) -> int:
        added = 0
        for src, targets in votes.items():
            total = sum(targets.values())
            target, n = targets.most_common(1)[0]
            if src != target and n >= min_votes and n / total >= 0.8 and src not in self.table and self.resolve(target) != src:
                self.table[src] = target
                self.info[src] = (method, n)
                added += 1
        return added


def _keys(roster: list[str] | None) -> frozenset[str]:
    return frozenset(map(player_key, roster or ()))


def _by_day(matches: list[RawMatch]) -> dict:
    out = defaultdict(list)
    for m in matches:
        out[m.ts.date()].append(m)
    return out


def _near(index: dict, ts: datetime):
    d = ts.date()
    for off in (0, -1, 1):
        yield from index.get(d + timedelta(days=off), ())


def learn_from_rosters(aliases: Aliases, detailed: list[RawMatch], valve: list[RawMatch]) -> int:
    """Two feeds describe the same five players on the same day: their two team names mean the same team."""
    index = _by_day(valve)
    votes: dict[str, Counter] = defaultdict(Counter)
    for m in detailed:
        for name, roster in ((m.name_a, m.roster_a), (m.name_b, m.roster_b)):
            keys = _keys(roster)
            if len(keys) < 5:
                continue
            found = set()
            for v in _near(index, m.ts):
                for vn, vr in ((v.name_a, v.roster_a), (v.name_b, v.roster_b)):
                    if vr and len(keys & _keys(vr)) >= 4:
                        found.add(team_key(vn))
            if len(found) == 1:
                votes[team_key(name)][found.pop()] += 1
    return aliases.learn(votes, "roster_overlap", 2)


def learn_from_results(aliases: Aliases, feed: list[RawMatch], known: list[RawMatch]) -> int:
    """Same day, one side already recognised, same winner: the other two names are candidates for one team."""
    index: dict = defaultdict(list)
    known_keys = set()
    for m in known:
        a, b = aliases.resolve(m.name_a), aliases.resolve(m.name_b)
        known_keys |= {a, b}
        index[m.ts.date()].append((a, b, m.winner))
    votes: dict[str, Counter] = defaultdict(Counter)
    for m in feed:
        a, b = aliases.resolve(m.name_a), aliases.resolve(m.name_b)
        if (a in known_keys) == (b in known_keys):
            continue
        seen, unseen, seen_won = (a, b, m.winner == 0) if a in known_keys else (b, a, m.winner == 1)
        found = {(y if x == seen else x) for x, y, w in _near(index, m.ts)
                 if seen in (x, y) and ((w == 0) == (x == seen)) == seen_won}
        if len(found) == 1:
            votes[unseen][found.pop()] += 1
    return aliases.learn(votes, "shared_results", 2)


def date_vetoes(aliases: Aliases, vetoes: list[RawMatch], dated: list[RawMatch]) -> tuple[list[RawMatch], dict]:
    """The veto feed has no dates. Take one from a dated match only when exactly one candidate fits.

    Match ids grow over time, so unique pairings give an id -> date curve that rules out rematches months apart.
    """
    index = defaultdict(list)
    for m in dated:
        a, b = aliases.resolve(m.name_a), aliases.resolve(m.name_b)
        index[(frozenset((a, b)), a if m.winner == 0 else b)].append(m)
    cand: list[tuple[RawMatch, list[datetime]]] = []
    for v in vetoes:
        a, b = aliases.resolve(v.name_a), aliases.resolve(v.name_b)
        winner_maps = max(v.score_a, v.score_b), min(v.score_a, v.score_b)
        hits = [m for m in index.get((frozenset((a, b)), a if v.winner == 0 else b), ())
                if m.best_of in (None, v.best_of)
                and (m.score_a is None or (max(m.score_a, m.score_b), min(m.score_a, m.score_b)) == winner_maps)]
        days: list[datetime] = []
        for ts in sorted(m.ts for m in hits):  # one match reported by two feeds counts once
            if not days or ts - days[-1] > 1.5 * DAY:
                days.append(ts)
        cand.append((v, days))
    anchors = sorted((int(v.ext_id), d[0].timestamp()) for v, d in cand if len(d) == 1)
    ids = [a[0] for a in anchors]
    if len(anchors) < 50:
        return [], {"dated": 0, "undated": len(vetoes)}

    def expected(match_id: int) -> float:
        i = bisect.bisect(ids, match_id)
        window = anchors[max(0, i - 25): i + 25]
        return statistics.median(t for _, t in window)

    out, stats = [], Counter()
    for v, days in cand:
        centre = expected(int(v.ext_id))
        ok = [d for d in days if abs(d.timestamp() - centre) <= 30 * 86400]
        if len(ok) != 1:
            stats["ambiguous" if ok else "no_match"] += 1
            continue
        day = ok[0].replace(hour=0, minute=0, second=0, microsecond=0)
        out.append(RawMatch(v.source, v.ext_id, day, False, v.name_a, v.name_b, v.winner, v.best_of, v.score_a, v.score_b,
                            v.event, v.stage, v.tier, v.lan, None, None, v.maps, []))
        stats["dated"] += 1
    return out, dict(stats)


def _add_maps(m: Merged, maps: list[MapResult]) -> None:
    if not maps:
        return
    if not m.maps or (len(maps) > len(m.maps)):
        m.maps = maps
        return
    pickers = {x.name: x.picker for x in maps if x.name and x.picker is not None}
    m.maps = [MapResult(x.no, x.name, x.rounds_a, x.rounds_b, x.winner, x.picker if x.picker is not None else pickers.get(x.name))
              for x in m.maps]
    names = {(x.rounds_a, x.rounds_b): x.name for x in maps if x.name}
    for x in m.maps:
        x.name = x.name or names.get((x.rounds_a, x.rounds_b))


def _neutral(m: Merged) -> Merged:
    """Order the two teams by name so that no feed's ordering (home side, seeding, ranking) can carry information."""
    if m.key_a <= m.key_b:
        return m
    m.key_a, m.key_b, m.name_a, m.name_b = m.key_b, m.key_a, m.name_b, m.name_a
    m.score_a, m.score_b, m.roster_a, m.roster_b = m.score_b, m.score_a, m.roster_b, m.roster_a
    m.winner = 1 - m.winner
    m.maps = [x.flipped() for x in m.maps]
    m.players = [replace(p, side=1 - p.side) for p in m.players]
    return m


def merge(aliases: Aliases, *feeds: list[RawMatch]) -> tuple[list[Merged], dict]:
    """Feeds are given in priority order. A record joins an existing match or starts a new one."""
    out: list[Merged] = []
    pairs: dict[frozenset, list[int]] = defaultdict(list)
    by_day: dict = defaultdict(list)
    stats: Counter = Counter()

    def fits(m: Merged, r: RawMatch, winner_key: str) -> bool:
        if r.source in m.ids or (m.key_a if m.winner == 0 else m.key_b) != winner_key:
            return False
        if r.score_a is not None and m.score_a is not None and \
                sorted((r.score_a, r.score_b)) != sorted((m.score_a, m.score_b)):
            return False
        if r.precise and m.precise:
            return abs(r.ts - m.ts) <= timedelta(hours=14)
        return abs((r.ts.date() - m.ts.date()).days) <= 1

    for feed in feeds:
        for r in feed:
            if r.event and EXHIBITION.search(r.event):
                stats["exhibition_skipped"] += 1
                continue
            a, b = aliases.resolve(r.name_a), aliases.resolve(r.name_b)
            if a == b:
                stats["same_team_skipped"] += 1
                continue
            win = a if r.winner == 0 else b
            options = [i for i in pairs.get(frozenset((a, b)), ()) if fits(out[i], r, win)]
            flip = None
            if options:
                i = min(options, key=lambda i: (abs((out[i].ts.date() - r.ts.date()).days), abs(out[i].ts - r.ts)))
                flip = out[i].key_a != a
            elif r.roster_a and r.roster_b:  # names disagree, but the ten players identify the match
                ka, kb = _keys(r.roster_a), _keys(r.roster_b)
                for i in _near(by_day, r.ts):
                    m = out[i]
                    if r.source in m.ids or not m.roster_a or not m.roster_b:
                        continue
                    ma, mb = _keys(m.roster_a), _keys(m.roster_b)
                    straight = min(len(ka & ma), len(kb & mb)) >= 4
                    crossed = min(len(ka & mb), len(kb & ma)) >= 4
                    if straight != crossed and (r.winner == m.winner) == straight:
                        flip = crossed
                        break
            if flip is None and r.source in ATTACH_ONLY:
                stats[f"dropped:{r.source}"] += 1
                continue
            if flip is None:
                m = Merged(a, b, r.name_a, r.name_b, r.ts, r.precise, r.winner, r.best_of, r.score_a, r.score_b, r.event,
                           r.stage, r.tier, r.lan, r.roster_a, r.roster_b, list(r.maps), r.players, {r.source: r.ext_id})
                out.append(m)
                pairs[frozenset((a, b))].append(len(out) - 1)
                by_day[r.ts.date()].append(len(out) - 1)
                stats[f"new:{r.source}"] += 1
                continue
            m = out[i]
            m.ids[r.source] = r.ext_id
            stats[f"joined:{r.source}"] += 1
            sa, sb = (r.score_b, r.score_a) if flip else (r.score_a, r.score_b)
            ra, rb = (r.roster_b, r.roster_a) if flip else (r.roster_a, r.roster_b)
            if r.precise and not m.precise:
                m.ts, m.precise = r.ts, True
            m.best_of = m.best_of or r.best_of
            if m.score_a is None:
                m.score_a, m.score_b = sa, sb
            m.event, m.stage, m.tier = m.event or r.event, m.stage or r.stage, m.tier or r.tier
            m.lan = r.lan if m.lan is None else m.lan
            m.roster_a, m.roster_b = m.roster_a or ra, m.roster_b or rb
            _add_maps(m, [x.flipped() for x in r.maps] if flip else list(r.maps))
            if not m.players and r.players:
                m.players = [replace(p, side=1 - p.side) for p in r.players] if flip else list(r.players)
    out = [_neutral(m) for m in out]
    out.sort(key=lambda m: (m.ts, m.uid))
    return out, dict(stats)


def content_hash(m: Merged) -> str:
    body = repr((m.key_a, m.key_b, m.ts, m.precise, m.winner, m.best_of, m.score_a, m.score_b, m.event, m.stage, m.tier, m.lan,
                 m.roster_a, m.roster_b, [(x.no, x.name, x.rounds_a, x.rounds_b, x.winner, x.picker) for x in m.maps],
                 [(p.side, p.nick, p.kills, p.deaths, p.adr, p.kast) for p in m.players], sorted(m.ids)))
    if not any(k in m.ids for k in FEEDS):
        body += str(m.available_ts)
    return hashlib.sha1(body.encode()).hexdigest()


def manual_aliases() -> dict[str, str]:
    return {k: v for k, v in MANUAL.items() if k != v}

