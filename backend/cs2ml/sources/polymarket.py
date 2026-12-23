"""Keyless CS2 schedule and results from Polymarket's documented public Gamma API.

Match metadata (teams, start, format, score) feeds the predictions. Prices are kept separately, to compare the model
with the market, and are never a model input.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ..http import Http, SourceError
from ..records import MapResult, RawMatch

URL = "https://gamma-api.polymarket.com/events/keyset"
SERIES = "10310"  # Counter-Strike
_TITLE = re.compile(r"^Counter-Strike:\s*(?P<a>.+?)\s+vs\.?\s+(?P<b>.+?)\s*\(BO(?P<bo>\d)\)(?:\s*-\s*(?P<event>.+))?$", re.I)


@dataclass(slots=True)
class MarketQuote:
    """Best prices for team A winning. Team B costs one minus the bid, because both sides share one order book."""
    market_id: str
    slug: str
    bid: float
    ask: float
    fee_rate: float
    liquidity: float


@dataclass(slots=True)
class FeedMatch:
    # uid is "ps:<PandaScore match id>" whenever the feed knows it, so two schedule feeds land on one fixture.
    uid: str
    source: str
    team_a: str
    team_b: str
    start_ts: datetime
    best_of: int | None
    status: str
    original_start_ts: datetime | None = None
    logo_a: str | None = None
    logo_b: str | None = None
    event: str | None = None
    stage: str | None = None
    tier: int | None = None
    score_a: int | None = None
    score_b: int | None = None
    map_scores: list | None = None
    winner: int | None = None
    roster_a: list | None = None
    roster_b: list | None = None
    market_prob_a: float | None = None
    quote: MarketQuote | None = None


def _ts(text) -> datetime | None:
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00").replace(" ", "T")).astimezone(timezone.utc)
    except ValueError:
        return None


def parse_score(text: str | None) -> tuple[int | None, int | None, list | None]:
    """'13-10,11-13,6-13|1-2|Bo3' -> (1, 2, [[13, 10], [11, 13], [6, 13]]). Placeholder map scores give None."""
    parts = (text or "").split("|")
    if len(parts) != 3 or not (m := re.fullmatch(r"(\d+)-(\d+)", parts[1])):
        return None, None, None
    a, b = int(m[1]), int(m[2])
    maps = []
    for chunk in parts[0].split(","):
        if (g := re.fullmatch(r"(\d+)-(\d+)", chunk)) and chunk != "000-000":
            maps.append([int(g[1]), int(g[2])])
        elif chunk != "NA":
            maps = None
            break
    if maps is not None:
        wins = [sum(x > y for x, y in maps), sum(y > x for x, y in maps)]
        if wins != [a, b]:
            maps = None  # incomplete or inconsistent: keep the series score only
    return a, b, maps or None


def _logo(url: str | None) -> str | None:
    """The feed uses one generic Counter-Strike picture for teams without a logo; treat that as no logo."""
    return None if not url or "/counter-strike-image" in url else url


def _quote(e: dict, money: dict) -> MarketQuote | None:
    """None unless both sides can be bought right now and the fee is of the documented kind."""
    fee = money.get("feeSchedule") or {}
    try:
        bid, ask = float(money["bestBid"]), float(money["bestAsk"])
        if money.get("feesEnabled") and fee["exponent"] != 1:
            return None
        rate = float(fee["rate"]) if money.get("feesEnabled") else 0.0
        ok = money.get("acceptingOrders") and 0 < bid < ask < 1
        return MarketQuote(str(money["id"]), str(e["slug"]), bid, ask, rate, float(money.get("liquidityNum") or 0)) if ok else None
    except (KeyError, TypeError, ValueError):
        return None


def parse_event(e: dict, now: datetime) -> FeedMatch | None:
    m = _TITLE.match(e.get("title") or "")
    start = _ts(e.get("startTime"))
    if not m or not start:
        return None  # futures and tournament-winner markets
    a, b, bo = m["a"].strip(), m["b"].strip(), int(m["bo"])
    if "tbd" in (a.lower(), b.lower()) or a.lower() == b.lower():
        return None
    money = next((x for x in e.get("markets") or [] if x.get("sportsMarketType") == "moneyline"), None)
    price, quote, settled, void = None, None, None, False
    if money:
        try:
            names, prices = json.loads(money["outcomes"]), [float(p) for p in json.loads(money["outcomePrices"])]
        except (KeyError, TypeError, ValueError):
            names, prices = [], []
        if len(names) == len(prices) == 2 and [n.strip().lower() for n in names] == [a.lower(), b.lower()]:
            if money.get("closed") and sorted(prices) == [0.0, 1.0]:
                settled = 0 if prices[0] == 1.0 else 1
            elif money.get("closed") and prices == [0.5, 0.5]:
                void = True  # the feed's own rule for matches that were cancelled or never finished
            elif not money.get("closed") and 0 < prices[0] < 1:
                price, quote = prices[0], _quote(e, money)
    sa, sb, maps = parse_score(e.get("score"))
    need = bo // 2 + 1
    winner = None
    if e.get("ended") and sa is not None and max(sa, sb) == need and sa != sb:
        winner = 0 if sa > sb else 1
        if settled is not None and settled != winner:
            winner = None  # the feed disagrees with itself: do not record a result
    elif settled is not None and sa is None:
        winner = settled  # older events carry the outcome but no score
    if winner is not None:
        status = "finished"
    elif e.get("closed") or e.get("ended"):
        status = "cancelled" if void else "unknown"  # forfeits and partial scores never settle
    elif e.get("live"):
        status = "live"
    elif start < now - timedelta(hours=6):
        status = "postponed" if start > now - timedelta(days=3) else "unknown"
    else:
        status = "scheduled"
    meta = e.get("eventMetadata") or {}
    logos = {str(t.get("name", "")).lower(): t.get("logo") for t in e.get("teams") or []}
    tier = str(meta.get("leagueTier") or "")
    return FeedMatch(
        uid=f"ps:{meta['pandascoreMatchId']}" if meta.get("pandascoreMatchId") else f"pm:{e['id']}", source="polymarket", team_a=a, team_b=b, start_ts=start, best_of=bo, status=status,
        original_start_ts=_ts(meta.get("originalStart")), logo_a=_logo(logos.get(a.lower())), logo_b=_logo(logos.get(b.lower())),
        event=meta.get("league") or m["event"], stage=meta.get("tournament"), tier=int(tier) if tier.isdigit() else None,
        score_a=sa, score_b=sb, map_scores=maps, winner=winner, market_prob_a=price if status == "scheduled" else None,
        quote=quote if status == "scheduled" else None)


def _events(http: Http, start: datetime, end: datetime, closed: bool):
    params = {"series_id": SERIES, "limit": 100, "closed": str(closed).lower(), "order": "startTime", "ascending": "true",
              "start_time_min": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "start_time_max": end.strftime("%Y-%m-%dT%H:%M:%SZ")}
    while True:
        page = http.json(URL, params=params)
        if not isinstance(page, dict) or not isinstance(page.get("events"), list):
            raise SourceError("Polymarket schedule layout changed")
        yield from page["events"]
        cursor = page.get("next_cursor")
        if not cursor or not page["events"]:
            return
        params["after_cursor"] = cursor


def fetch(http: Http, start: datetime, end: datetime, now: datetime) -> list[FeedMatch]:
    out: dict[str, FeedMatch] = {}
    for closed in (False, True):
        for e in _events(http, start, end, closed):
            f = parse_event(e, now)
            # An event is sometimes cancelled and listed again: the live listing wins.
            if f and not (f.uid in out and f.status in ("cancelled", "unknown")):
                out[f.uid] = f
    return list(out.values())


def settled_tokens(http: Http, start: datetime, end: datetime, now: datetime) -> dict[str, tuple[str, int]]:
    """uid -> (price history id of team A, start time) for finished matches that were traded."""
    out = {}
    for e in _events(http, start, end, True):
        f = parse_event(e, now)
        money = next((x for x in e.get("markets") or [] if x.get("sportsMarketType") == "moneyline"), None)
        if f and f.status == "finished" and money and money.get("clobTokenIds") and float(money.get("volumeNum") or 0) > 0:
            out[f.uid] = (json.loads(money["clobTokenIds"])[0], int(f.start_ts.timestamp()))
    return out


def to_raw(f) -> RawMatch | None:
    """A finished feed match (FeedMatch or a stored Fixture) as history. Maps have scores but no names."""
    if f.status != "finished" or f.winner is None:
        return None
    names = (f.team_a, f.team_b) if hasattr(f, "team_a") else (f.team_a_name, f.team_b_name)
    maps = [MapResult(i + 1, None, a, b, 0 if a > b else 1) for i, (a, b) in enumerate(f.map_scores or []) if a != b]
    return RawMatch(f.source, f.uid, f.start_ts, True, *names, f.winner, f.best_of, f.score_a, f.score_b,
                    f.event, f.stage, None, None, f.roster_a, f.roster_b, maps, [])
