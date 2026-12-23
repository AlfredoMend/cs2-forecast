"""Pre-match features.

One engine serves training and live prediction. It replays history in time order and only learns from a match once
its result was available, so a feature can never see its own match or anything later. Lineups and player statistics
arrive later than results (the detailed feeds are published in batches), and training reproduces that delay.
"""
from __future__ import annotations

import bisect
import heapq
import math
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import cg

from .merge import Merged
from .names import player_key

DAY = 86400.0
Q = math.log(10) / 400
DETAIL_LAG = timedelta(days=7)  # observed gap between a match and its row in the detailed history feed


@dataclass
class EloParams:
    k: float = 34.0  # tuned on 2025-01..2026-10-14, before the held-out test window
    k_new: float = 2.5  # extra gain for teams with few matches
    new_decay: float = 20.0
    start: float = 1400.0
    sweep: float = 1.25  # multiplier for a win without dropping a map
    bo1: float = 1.0
    k_player: float = 26.0
    k_map: float = 14.0
    k_fast: float = 70.0
    k_slow: float = 14.0
    k_margin: float = 60.0
    map_decay: float = 0.985


@dataclass(slots=True)
class Rec:
    ts: float
    opp: str
    won: int
    exp: float
    opp_elo: float
    round_diff: float | None  # mean per-map round share above 0.5
    bo: int | None
    score: tuple[int, int] | None
    event: str | None
    uid: str


@dataclass(slots=True)
class MapState:
    offset: float = 0.0
    n: float = 0.0
    wins: float = 0.0
    picks: float = 0.0
    total: int = 0
    total_wins: int = 0
    recent: deque = field(default_factory=lambda: deque(maxlen=10))


@dataclass(slots=True)
class PlayerState:
    nick: str
    elo: float
    n: int = 0
    last_ts: float = 0.0
    lines: deque = field(default_factory=lambda: deque(maxlen=40))  # (ts, rating, kd, adr, kast, kpr)


@dataclass(slots=True)
class TeamState:
    key: str
    name: str
    elo: float
    fast: float = 1400.0  # same Elo with a high gain: current shape
    slow: float = 1400.0  # and with a low gain: long-term class
    margin: float = 1400.0  # learns from how clearly maps were won, not only from who won
    rating: float = 1500.0  # Glicko
    rd: float = 350.0
    n: int = 0
    wins: int = 0
    last_ts: float = 0.0
    recs: deque = field(default_factory=lambda: deque(maxlen=120))
    maps: dict = field(default_factory=dict)
    lineups: deque = field(default_factory=lambda: deque(maxlen=60))  # (ts, tuple of player keys)
    vrs: tuple | None = None  # (published ts, rank, points)


def player_rating(kills, deaths, assists, adr, kast, rounds) -> float | None:
    """Public approximation of an HLTV-style 2.0 rating from box-score numbers. An estimate, and labelled so."""
    if not rounds or None in (kills, deaths, adr, kast):
        return None
    kpr, dpr, apr = kills / rounds, deaths / rounds, (assists or 0) / rounds
    impact = 2.13 * kpr + 0.42 * apr - 0.41
    return 0.0073 * kast + 0.3591 * kpr - 0.5329 * dpr + 0.2372 * impact + 0.0032 * adr + 0.1587


def win_prob(diff: float) -> float:
    return 1.0 / (1.0 + 10 ** (-diff / 400))


def logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def _glicko_g(rd: float) -> float:
    return 1 / math.sqrt(1 + 3 * Q * Q * rd * rd / math.pi ** 2)


def _dominance(m: Merged) -> float:
    """Mean per-map performance of team A in [0, 1]: half the map result, half its round share stretched around 0.5."""
    vals = []
    for x in m.maps:
        if x.rounds_a is not None and x.rounds_a + x.rounds_b >= 13:
            share = x.rounds_a / (x.rounds_a + x.rounds_b)
            vals.append(0.35 * (1 - x.winner) + 0.65 * min(1.0, max(0.0, 0.5 + 2.0 * (share - 0.5))))
    if vals:
        return sum(vals) / len(vals)
    if m.score_a is not None and m.score_a + m.score_b > 0:  # map score only: assume average margins
        return 0.5 + 0.32 * (m.score_a - m.score_b) / (m.score_a + m.score_b)
    return 0.5 + (0.22 if m.winner == 0 else -0.22)


class SolvedRatings:
    """Team strength solved over the whole results graph at once.

    Elo freezes what an opponent was worth on match day. Here every past result is re-read with today's knowledge of
    both teams: find the strengths that best explain all recent map margins, weighting matches by age. Two half-lives
    separate current shape from lasting class. Only results already available at solve time take part.
    """
    HALF_LIVES = (60.0, 250.0)
    SHRINK = 0.1  # pull towards the average team, in units of matches
    REFRESH = 2 * DAY

    def __init__(self):
        self.index: dict[str, int] = {}
        self.rows: list[tuple] = []
        self.values = [np.zeros(0), np.zeros(0)]
        self.support = [np.zeros(0), np.zeros(0)]
        self.solved_at = -1e18

    def add(self, a: str, b: str, ts: float, dominance: float, maps: int) -> None:
        i, j = self.index.setdefault(a, len(self.index)), self.index.setdefault(b, len(self.index))
        self.rows.append((i, j, ts, dominance - 0.5, math.sqrt(maps or 1.5)))

    def solve(self, now: float, force: bool = False) -> None:
        if not self.rows or (not force and now - self.solved_at < self.REFRESH):
            return
        self.solved_at = now
        n, data = len(self.index), np.array(self.rows)
        for k, half_life in enumerate(self.HALF_LIVES):
            d = data[data[:, 2] > now - 4 * half_life * DAY]
            i, j = d[:, 0].astype(int), d[:, 1].astype(int)
            w = d[:, 4] * 0.5 ** ((now - d[:, 2]) / DAY / half_life)
            weight = np.bincount(i, w, n) + np.bincount(j, w, n)
            off = sp.coo_matrix((-w, (i, j)), (n, n)).tocsr()
            rhs = np.bincount(i, w * d[:, 3], n) - np.bincount(j, w * d[:, 3], n)
            start = np.zeros(n)
            start[:len(self.values[k])] = self.values[k]
            self.values[k], _ = cg(sp.diags(weight + self.SHRINK) + off + off.T, rhs, x0=start, rtol=1e-5, maxiter=300)
            self.support[k] = weight

    def get(self, key: str) -> tuple[float, float, float, float]:
        """(current shape, lasting class, evidence behind each in weighted matches); 400 points = one full map margin."""
        i = self.index.get(key, -1)
        if i < 0 or i >= len(self.support[0]):
            return 0.0, 0.0, 0.0, 0.0
        return self.values[0][i] * 400, self.values[1][i] * 400, float(self.support[0][i]), float(self.support[1][i])


class RosterRatings:
    """Strength carried by the players on the roster rather than by the name of the team.

    Every recent map margin is explained by the average effect of the five players on each side plus a small effect of
    the team itself, solved together. When a player moves, their share of the strength moves with them at once, while
    team ratings need many matches to notice. Lineups count only from the day they were published.
    """
    HALF_LIFE = 180.0
    SHRINK_TEAM, SHRINK_PLAYER = 20.0, 0.15  # pull towards average, in units of matches
    REFRESH = 3 * DAY

    def __init__(self):
        self.index: dict[tuple[str, str], int] = {}
        self.rows: dict[str, tuple] = {}
        self.values = np.zeros(0)
        self.solved_at = -1e18

    def put(self, uid: str, ts: float, sides, dominance: float, maps: int) -> None:
        """`sides` is ((team, lineup), (team, lineup)) as known when the result came in."""
        cols, vals = [], []
        for (team, lineup), sign in zip(sides, (1.0, -1.0)):
            cols.append(self.index.setdefault(("team", team), len(self.index)))
            vals.append(sign)
            for k in lineup or ():
                cols.append(self.index.setdefault(("player", k), len(self.index)))
                vals.append(sign / len(lineup))
        self.rows[uid] = (ts, dominance - 0.5, math.sqrt(maps or 1.5), cols, vals, sides)

    def publish(self, uid: str, lineups, dominance: float, maps: int) -> None:
        """The lineups that really played are out. A side that was not published keeps the one assumed before."""
        if uid in self.rows:
            ts, sides = self.rows[uid][0], self.rows[uid][5]
            self.put(uid, ts, tuple((team, new or old) for (team, old), new in zip(sides, lineups)), dominance, maps)

    def solve(self, now: float, force: bool = False) -> None:
        if not self.rows or (not force and now - self.solved_at < self.REFRESH):
            return
        self.solved_at, oldest = now, now - 4 * self.HALF_LIFE * DAY
        self.rows = {u: r for u, r in self.rows.items() if r[0] > oldest}
        rows, n = list(self.rows.values()), len(self.index)
        if not rows:
            return
        ends = np.cumsum([0] + [len(r[3]) for r in rows])
        X = sp.csr_matrix((np.concatenate([r[4] for r in rows]), np.concatenate([r[3] for r in rows]), ends), (len(rows), n))
        w = np.array([r[2] for r in rows]) * 0.5 ** ((now - np.array([r[0] for r in rows])) / DAY / self.HALF_LIFE)
        shrink = np.array([self.SHRINK_TEAM if kind == "team" else self.SHRINK_PLAYER for kind, _ in self.index])
        weighted = X.multiply(w[:, None]).tocsr()
        A, start = (weighted.T @ X + sp.diags(shrink)).tocsr(), np.zeros(n)
        start[:len(self.values)] = self.values
        self.values, _ = cg(A, weighted.T @ np.array([r[1] for r in rows]), x0=start, rtol=1e-4, maxiter=200, M=sp.diags(1 / A.diagonal()))

    def get(self, team: str, lineup) -> float:
        """400 points = one full map margin above an average roster. An unknown player or lineup counts as average."""
        def value(kind, key):
            i = self.index.get((kind, key), -1)
            return float(self.values[i]) if 0 <= i < len(self.values) else 0.0
        return 400 * (value("team", team) + (sum(value("player", k) for k in lineup) / len(lineup) if lineup else 0.0))


class Engine:
    def __init__(self, params: EloParams | None = None):
        self.p = params or EloParams()
        self.teams: dict[str, TeamState] = {}
        self.players: dict[str, PlayerState] = {}
        self.h2h: dict[tuple[str, str], list] = defaultdict(list)  # (ts, winner is first, p first, uid, maps)
        self.top_elo = 1650.0
        self.map_seen: deque = deque(maxlen=1500)  # (ts, map) of recent maps: defines the active pool
        self._since_top = 0
        self.solved = SolvedRatings()
        self.rosters = RosterRatings()

    # ---- state access -------------------------------------------------------------------------------------------

    def team(self, key: str, name: str | None = None) -> TeamState:
        t = self.teams.get(key)
        if t is None:
            t = self.teams[key] = TeamState(key, name or key, self.p.start)
        elif name:
            t.name = name
        return t

    def lineup(self, t: TeamState, ts: float, max_age_days: float = 120) -> tuple[str, ...] | None:
        if t.lineups and ts - t.lineups[-1][0] <= max_age_days * DAY:
            return t.lineups[-1][1]
        return None

    def active_maps(self, ts: float) -> list[str]:
        counts: dict[str, int] = defaultdict(int)
        for when, name in self.map_seen:
            if ts - when <= 75 * DAY:
                counts[name] += 1
        total = sum(counts.values())
        return sorted(m for m, c in counts.items() if total and c / total >= 0.03)

    # ---- learning -----------------------------------------------------------------------------------------------

    def learn_result(self, m: Merged) -> None:
        p, ts = self.p, m.ts.timestamp()
        a, b = self.team(m.key_a, m.name_a), self.team(m.key_b, m.name_b)
        won = 1 - m.winner
        ea = win_prob(a.elo - b.elo)
        shares = [x.rounds_a / (x.rounds_a + x.rounds_b) - 0.5 for x in m.maps if x.rounds_a is not None and x.rounds_a + x.rounds_b > 0]
        diff = sum(shares) / len(shares) if shares else None
        score = (m.score_a, m.score_b) if m.score_a is not None else None
        mult = p.bo1 if m.best_of == 1 else (p.sweep if score and min(score) == 0 else 1.0)
        for t, o, s, e, d, sc in ((a, b, won, ea, diff, score),
                                  (b, a, 1 - won, 1 - ea, None if diff is None else -diff, score and (score[1], score[0]))):
            insert_by_time(t.recs, Rec(ts, o.key, s, e, o.elo, d, m.best_of, sc, m.event, m.uid), key=lambda r: r.ts)
        insert_by_time(self.h2h[tuple(sorted((a.key, b.key)))],
                       (ts, m.winner == (0 if a.key < b.key else 1), ea if a.key < b.key else 1 - ea, m.uid, [x for x in m.maps if x.name]))
        # Glicko-1 with rating deviation growing during inactivity
        pre = []
        for t in (a, b):
            days = max(0.0, (ts - t.last_ts) / DAY) if t.last_ts else 0.0
            t.rd = min(350.0, math.sqrt(t.rd ** 2 + 180.0 * days))
            pre.append((t.rating, t.rd))
        for i, (t, s) in enumerate(((a, won), (b, 1 - won))):
            (r, rd), (ro, rdo) = pre[i], pre[1 - i]
            g = _glicko_g(rdo)
            e = 1 / (1 + 10 ** (-g * (r - ro) / 400))
            d2 = 1 / (Q * Q * g * g * e * (1 - e))
            denom = 1 / rd ** 2 + 1 / d2
            t.rating, t.rd = r + Q / denom * g * (s - e), max(40.0, math.sqrt(1 / denom))
        ef, es, em = win_prob(a.fast - b.fast), win_prob(a.slow - b.slow), win_prob((a.margin - b.margin) * 0.8)
        dominance = _dominance(m)
        self.solved.add(a.key, b.key, ts, dominance, len(m.maps))
        self.rosters.put(m.uid, ts, ((a.key, self.lineup(a, ts)), (b.key, self.lineup(b, ts))), dominance, len(m.maps))
        for t, sign in ((a, 1), (b, -1)):
            boost = 1 + p.k_new * math.exp(-t.n / p.new_decay)
            t.fast += sign * p.k_fast * mult * (won - ef)
            t.slow += sign * p.k_slow * mult * boost * (won - es)
            t.margin += sign * p.k_margin * boost * (dominance - em)
        for t, delta in ((a, won - ea), (b, ea - won)):
            t.elo += p.k * mult * (1 + p.k_new * math.exp(-t.n / p.new_decay)) * delta
            t.n += 1
            t.last_ts = max(t.last_ts, ts)
        a.wins, b.wins = a.wins + won, b.wins + 1 - won
        self._learn_maps(a, b, m, ts)
        self._since_top += 1
        if self._since_top >= 150:
            self._since_top = 0
            active = sorted((t.elo for t in self.teams.values() if ts - t.last_ts < 90 * DAY and t.n >= 10), reverse=True)
            if len(active) >= 60:
                self.top_elo = active[29]
        if not (m.roster_a or m.roster_b):
            self._learn_players(a, b, m, ts, None, None)

    def _learn_maps(self, a: TeamState, b: TeamState, m: Merged, ts: float) -> None:
        for x in m.maps:
            if not x.name:
                continue
            self.map_seen.append((ts, x.name))
            sa, sb = a.maps.setdefault(x.name, MapState()), b.maps.setdefault(x.name, MapState())
            e = win_prob((a.elo + sa.offset - b.elo - sb.offset) * 0.7)
            s = 1 - x.winner
            if x.rounds_a is not None and x.rounds_a + x.rounds_b > 0:  # half result, half round share
                s = 0.5 * s + 0.5 * min(1.0, max(0.0, 0.5 + 1.6 * (x.rounds_a / (x.rounds_a + x.rounds_b) - 0.5)))
            for st, sign, win, side in ((sa, 1, 1 - x.winner, 0), (sb, -1, x.winner, 1)):
                st.offset = st.offset * self.p.map_decay + sign * self.p.k_map * (s - e)
                st.n, st.wins, st.picks = st.n * 0.97 + 1, st.wins * 0.97 + win, st.picks * 0.97 + (x.picker == side)
                st.total, st.total_wins = st.total + 1, st.total_wins + win
                insert_by_time(st.recent, (ts, win, (x.rounds_a, x.rounds_b) if side == 0 else (x.rounds_b, x.rounds_a), m.uid))

    def learn_details(self, m: Merged) -> None:
        """Lineups and player statistics, once the detailed feeds have published them."""
        ts = m.ts.timestamp()
        a, b = self.team(m.key_a), self.team(m.key_b)
        rosters = []
        for t, roster in ((a, m.roster_a), (b, m.roster_b)):
            keys = None
            if roster:
                keys = tuple(sorted(map(player_key, roster)))
                known = [self.players[k].elo for k in keys if k in self.players]
                base = (sum(known) / len(known) if len(known) >= 2 else min(t.elo, 1500.0)) - 15
                for k, nick in zip(sorted(map(player_key, roster)), sorted(roster, key=player_key)):
                    if k not in self.players:
                        self.players[k] = PlayerState(nick, base)
                    self.players[k].nick = nick
                if len(keys) >= 4:
                    insert_by_time(t.lineups, (ts, keys))
            rosters.append(keys)
        self.rosters.publish(m.uid, [r if r and len(r) >= 4 else None for r in rosters], _dominance(m), len(m.maps))
        self._learn_players(a, b, m, ts, *rosters)
        for line in m.players:
            r = player_rating(line.kills, line.deaths, line.assists, line.adr, line.kast, line.rounds)
            st = self.players.get(player_key(line.nick))
            if r is not None and st is not None and 0.05 < r < 3:
                opp = b if line.side == 0 else a
                own = a if line.side == 0 else b
                adj = r + 0.25 * (win_prob(opp.elo - own.elo) - 0.5)  # credit for doing it against stronger opponents
                st.lines.append((ts, adj, line.kills / max(1.0, line.deaths), line.adr, line.kast, line.kills / line.rounds))

    def _learn_players(self, a, b, m, ts, ra, rb) -> None:
        ra, rb = ra or self.lineup(a, ts), rb or self.lineup(b, ts)
        pa, pb = self._mean_elo(ra), self._mean_elo(rb)
        pa, pb = pa if pa is not None else a.elo, pb if pb is not None else b.elo
        e, s = win_prob(pa - pb), 1 - m.winner
        for roster, delta in ((ra, s - e), (rb, e - s)):
            for k in roster or ():
                if st := self.players.get(k):
                    st.elo += self.p.k_player * (1 + math.exp(-st.n / 15)) * delta
                    st.n += 1
                    st.last_ts = max(st.last_ts, ts)

    def _mean_elo(self, roster) -> float | None:
        vals = [self.players[k].elo for k in roster or () if k in self.players]
        return sum(vals) / len(vals) if len(vals) >= 4 else None

    # ---- features ----------------------------------------------------------------------------------------------

    def view(self, key: str, ts: float, roster: list[str] | None = None) -> dict:
        """Everything about one team as known at `ts`."""
        t = self.teams.get(key) or TeamState(key, key, self.p.start)
        recs = t.recs
        lineup = tuple(sorted(map(player_key, roster))) if roster else self.lineup(t, ts)

        def last(n):
            return list(recs)[-n:]

        def within(days):
            return [r for r in recs if ts - r.ts <= days * DAY]

        def beyond(rows, prior=5.0):  # wins above what the ratings expected against those opponents
            return sum(r.won - r.exp for r in rows) / (len(rows) + prior)

        rows20, rows10, month, quarter = last(20), last(10), within(30), within(90)
        res20 = [r.won - r.exp for r in rows20]
        mean20 = sum(res20) / len(res20) if res20 else 0.0
        top = [r for r in recs if r.opp_elo >= self.top_elo and ts - r.ts < 270 * DAY]
        days = (ts - t.last_ts) / DAY if t.last_ts else 365.0
        out = {
            "elo": t.elo, "elo_fast": t.fast, "elo_slow": t.slow, "margin_elo": t.margin, "glicko": t.rating, "rd": min(350.0, math.sqrt(t.rd ** 2 + 180.0 * max(0.0, days))) if t.last_ts else 350.0,
            "n": t.n, "win_rate": (t.wins + 2.5) / (t.n + 5),
            "beyond30": beyond(month), "beyond90": beyond(quarter),
            "consistency": -math.sqrt(sum((x - mean20) ** 2 for x in res20) / len(res20)) if len(res20) >= 5 else -0.45,
            "opp_strength": sum(r.opp_elo for r in rows10) / len(rows10) if rows10 else self.p.start,
            "vs_top": (sum(r.won - r.exp for r in top)) / (len(top) + 5), "n_top": len(top),
            "inactive_days": min(days, 120.0), "rest_days": min(days, 21.0),
            "load7": sum(1 for r in recs if ts - r.ts < 7 * DAY), "load30": len(month),
            "vrs_points": t.vrs[2] if t.vrs and ts - t.vrs[0] < 100 * DAY else math.nan,
            "vrs_rank": t.vrs[1] if t.vrs and ts - t.vrs[0] < 100 * DAY else math.nan,
        }
        stats = [(st, [x for x in st.lines if ts - x[0] < 200 * DAY]) for k in lineup or () if (st := self.players.get(k))]
        ratings, forms, adrs, kasts = [], [], [], []
        for _, lines in stats:
            if len(lines) >= 3:
                w = [0.5 ** ((ts - x[0]) / DAY / 60) for x in lines]
                long = (sum(a * x[1] for a, x in zip(w, lines)) + 3.0) / (sum(w) + 3.0)  # shrunk towards 1.00
                ratings.append(long)
                recent = [x[1] for x in lines[-5:]]
                forms.append(sum(recent) / len(recent) - long)
                adrs.append(sum(a * x[3] for a, x in zip(w, lines)) / sum(w))
                kasts.append(sum(a * x[4] for a, x in zip(w, lines)) / sum(w))
        enough = len(ratings) >= 4
        pelo = self._mean_elo(lineup)
        out |= {
            "player_elo": pelo if pelo is not None else t.elo, "has_lineup": int(pelo is not None), "n_player_stats": len(ratings),
            "p_rating": sum(ratings) / len(ratings) if enough else math.nan, "p_star": max(ratings) if enough else math.nan,
            "p_weak": min(ratings) if enough else math.nan, "p_form": sum(forms) / len(forms) if enough else math.nan,
            "p_adr": sum(adrs) / len(adrs) if enough else math.nan, "p_kast": sum(kasts) / len(kasts) if enough else math.nan,
        }
        out["shape"], out["class"], out["support"], out["support_long"] = self.solved.get(key)
        core, new_faces = 0, 0
        if lineup:
            line = set(lineup)
            past = [(w, set(r)) for w, r in t.lineups if ts - w < 240 * DAY]
            core = sum(1 for _, r in past if len(line & r) >= 5 or line == r)
            new_faces = sum(1 for k in lineup if sum(1 for _, r in past if k in r) < 4) if len(past) >= 4 else 0
        out |= {"together": math.log1p(core), "new_faces": new_faces, "roster": self.rosters.get(key, lineup)}
        out["lineup"] = lineup
        return out

    def map_table(self, ka: str, kb: str, ts: float, best_of: int | None) -> tuple[list[dict], float]:
        """Per-map win probabilities, how likely each map is to be played, and the resulting series probability."""
        a, b = self.teams.get(ka), self.teams.get(kb)
        pool = self.active_maps(ts)
        if not a or not b or not pool:
            return [], 0.5
        rows = []
        for name in pool:
            x, y = a.maps.get(name) or MapState(), b.maps.get(name) or MapState()
            p = win_prob((a.elo + x.offset - b.elo - y.offset) * 0.7)
            rows.append({"map": name, "p": p, "xa": x, "xb": y})
        na, nb = sum(r["xa"].n for r in rows), sum(r["xb"].n for r in rows)
        k = len(rows)
        play_a = [(r["xa"].n + 1) / (na + k) for r in rows]
        play_b = [(r["xb"].n + 1) / (nb + k) for r in rows]
        pick_a = _norm([(r["xa"].picks + 0.5 * pl) * pl for r, pl in zip(rows, play_a)])
        pick_b = _norm([(r["xb"].picks + 0.5 * pl) * pl for r, pl in zip(rows, play_b)])
        both = _norm([x * y for x, y in zip(play_a, play_b)])
        ps = [r["p"] for r in rows]
        own, other = sum(w * p for w, p in zip(pick_a, ps)), sum(w * p for w, p in zip(pick_b, ps))
        open_ = sum(w * p for w, p in zip(both, ps))
        if best_of == 1:
            series, weights = open_, both
        elif best_of == 5:
            series = _best_of([own, other, own, other, open_])
            weights = [min(1.0, 2 * (x + y) / 2 + z / 2) for x, y, z in zip(pick_a, pick_b, both)]
        else:
            series = own * other + (own * (1 - other) + (1 - own) * other) * open_
            weights = [min(1.0, 1 - (1 - x) * (1 - y) * (1 - 0.4 * z)) for x, y, z in zip(pick_a, pick_b, both)]
        for r, w in zip(rows, weights):
            r["play"] = w
        return rows, series

    def h2h_view(self, ka: str, kb: str, ts: float) -> dict:
        first = ka < kb
        rows = [r for r in self.h2h.get(tuple(sorted((ka, kb))), ()) if ts - r[0] < 540 * DAY]
        w = [0.5 ** ((ts - r[0]) / DAY / 180) for r in rows]
        score = sum(x * ((r[1] == first) - (r[2] if first else 1 - r[2])) for x, r in zip(w, rows))
        return {"n": len(rows), "resid": score / (sum(w) + 4.0), "days": (ts - rows[-1][0]) / DAY if rows else math.nan}

    def features(self, ka: str, kb: str, when: datetime, best_of: int | None, roster_a=None, roster_b=None) -> tuple[dict, dict]:
        ts = when.timestamp()
        va, vb = self.view(ka, ts, roster_a), self.view(kb, ts, roster_b)
        _, series = self.map_table(ka, kb, ts, best_of)
        h = self.h2h_view(ka, kb, ts)
        f = {f"d_{k}": va[k] - vb[k] for k in DIFFS}
        f["d_log_n"] = math.log1p(va["n"]) - math.log1p(vb["n"])
        ranks = va["vrs_rank"], vb["vrs_rank"]
        f["d_vrs_rank"] = math.log(ranks[1]) - math.log(ranks[0]) if ranks[0] == ranks[0] and ranks[1] == ranks[1] else math.nan
        f["d_map_series"] = logit(series)
        f["d_h2h"] = h["resid"]
        f["s_best_of"] = best_of or 3
        f["s_strength"] = (va["elo"] + vb["elo"]) / 2
        f["s_min_n"] = math.log1p(min(va["n"], vb["n"]))
        f["s_rd"] = math.sqrt(va["rd"] ** 2 + vb["rd"] ** 2)
        f["s_h2h_n"] = math.log1p(h["n"])
        f["s_support"] = math.log1p(min(va["support"], vb["support"]))
        return f, {"a": va, "b": vb, "h2h": h}


DIFFS = ["shape", "class", "elo", "elo_fast", "elo_slow", "margin_elo", "glicko", "player_elo", "win_rate", "beyond30", "beyond90",
         "opp_strength", "vs_top", "inactive_days", "rest_days", "load7", "load30", "vrs_points", "p_rating", "p_star",
         "p_weak", "p_form", "p_adr", "p_kast", "roster", "together", "new_faces", "rd"]


def _norm(xs):
    t = sum(xs)
    return [x / t for x in xs]


def _best_of(ps: list[float]) -> float:
    """Probability of winning the majority of independent maps."""
    dist = [1.0]
    for p in ps:
        dist = [(dist[i] if i < len(dist) else 0) * (1 - p) + (dist[i - 1] * p if i else 0) for i in range(len(dist) + 1)]
    return sum(dist[len(ps) // 2 + 1:])


def insert_by_time(q: deque | list, item, key=lambda x: x[0]) -> None:
    """Append while keeping time order: some results and lineups are published weeks after newer ones."""
    if not q or key(q[-1]) <= key(item):
        q.append(item)
        return
    rows = list(q)
    bisect.insort(rows, item, key=key)
    q.clear()
    q.extend(rows)


def detail_ts(m: Merged, snapshots: list[datetime]) -> datetime:
    """When this match's lineup became public: with the history feed, else with the Valve snapshot that listed it."""
    options = []
    if "kaggle_history" in m.ids:
        options.append(m.ts + DETAIL_LAG)
    if m.valve_listed:
        options.append(m.valve_listed)
    elif "valve_vrs" in m.ids:  # listed in the oldest snapshot of the archive: assume the usual monthly rhythm
        i = bisect.bisect_right(snapshots, m.ts)
        options.append(snapshots[i] + timedelta(days=1) if i < len(snapshots) else m.ts + timedelta(days=35))
    return max(m.available_ts, min(options)) if options else m.available_ts


def replay(matches: list[Merged], rankings: list[dict], params: EloParams | None = None, until: datetime | None = None,
           on_match=None) -> Engine:
    """Replay history. `on_match(engine, match)` runs before anything from that match, or later, has been learned.

    With `until`, returns the state for a live prediction at that moment: every detail already published is used.
    """
    engine = Engine(params)
    published = sorted({r["date"] for r in rankings})
    # The first published snapshot (2024-08) is months newer than the first matches, so earlier lineups are released
    # as if snapshots had always been monthly.
    if published:
        d = published[0] - timedelta(days=30)
        while d > datetime(2023, 9, 1, tzinfo=d.tzinfo):
            published.insert(0, d)
            d -= timedelta(days=30)
    queue: list[tuple] = []
    for i, m in enumerate(matches):
        if until is not None and m.available_ts > until:
            continue
        heapq.heappush(queue, (m.available_ts, 0, i, "result", m))
        if m.roster_a or m.roster_b:
            ready = detail_ts(m, published)
            heapq.heappush(queue, (min(ready, until) if until else ready, 1, i, "detail", m))
    by_date = defaultdict(list)
    for r in rankings:
        by_date[r["date"]].append(r)
    for j, (date, rows) in enumerate(sorted(by_date.items())):
        ready = date + timedelta(days=1)
        if until is None or ready <= until:
            heapq.heappush(queue, (ready, 2, -1 - j, "rank", rows))

    def drain(limit: datetime | None):
        while queue and (limit is None or queue[0][0] <= limit):
            ready, _, _, kind, obj = heapq.heappop(queue)
            if kind == "result":
                engine.learn_result(obj)
            elif kind == "detail":
                engine.learn_details(obj)
            else:
                for r in obj:
                    t = engine.team(r["key"])
                    if not t.vrs or t.vrs[0] < ready.timestamp() or t.vrs[1] > r["rank"]:
                        t.vrs = (ready.timestamp(), r["rank"], r["points"])

    if on_match:
        for m in sorted(matches, key=lambda m: m.ts):
            drain(m.ts)
            engine.solved.solve(m.ts.timestamp())
            engine.rosters.solve(m.ts.timestamp())
            on_match(engine, m)
    drain(until)
    for ratings in (engine.solved, engine.rosters):
        ratings.solve((until or max(m.available_ts for m in matches)).timestamp(), force=True)
    return engine
