"""Would following the model against the market have paid? Real past prices, and predictions made without the results.

Polymarket keeps detailed price history for about 90 days, so that is the window. Run it with
`python -m cs2ml.cli market-backtest`; the result is stored in market_backtest.json and shown on the site.
"""
from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import httpx
import pandas as pd
from sqlalchemy import select

from . import db, market, store
from .evaluation import compare, summary
from .http import Http
from .models import expit
from .sources import polymarket
from .train import GAP, build_dataset, fit_members, fit_temperature

log = logging.getLogger(__name__)
DAYS = 88
HALF_SPREAD = 0.01  # history has the last traded price only; buyers usually pay about a cent more
FEE = 0.05  # today's rate for sports, applied to the whole window
PRICES = "https://data-api.polymarket.com/v2/prices-history"


def walk_forward(matches, rankings, algorithm: str, start: pd.Timestamp) -> pd.DataFrame:
    """Predictions of the deployed algorithm, retrained every week on earlier matches only, like the live site."""
    d = build_dataset(matches, rankings)
    edges = list(pd.date_range(start - pd.Timedelta(days=91), d.ts.max() + pd.Timedelta(days=7), freq="7D"))
    z = []
    for lo, hi in zip(edges, edges[1:]):
        past, now = d[d.ts < lo - GAP], d[(d.ts >= lo) & (d.ts < hi)]
        if len(now):
            members = fit_members(algorithm, past).values()
            z.append(sum(pd.Series(m.logits(now), now.index) for m in members) / len(members))
    z, out = pd.concat(z), []
    for lo, hi in zip(edges, edges[1:]):
        now = z.index[(d.ts[z.index] >= max(lo, start)) & (d.ts[z.index] < hi)]
        if len(now):  # calibration, too, is learned from earlier weeks only
            past = z.index[d.ts[z.index] < lo - GAP]
            out.append(pd.Series(expit(fit_temperature(z[past], d.y[past]) * z[now]), now))
    p = pd.concat(out)
    return d.loc[p.index].assign(p=p)


def last_prices(tokens: dict[str, tuple[str, int]]) -> dict[str, float]:
    """uid -> last traded price of team A at least a minute before the start, if it traded in the two hours before that."""
    client = httpx.Client(timeout=10, headers={"User-Agent": "cs2-match-predictor/1.0"}, transport=httpx.HTTPTransport(retries=2))

    def ask(item):
        uid, (token, start) = item
        at = start - 60
        for wait in (5, 15, 45, None):  # the service slows down heavy users for a while
            try:
                r = client.get(PRICES, params={"token_id": token, "as_of": at})
                r.raise_for_status()
                break
            except httpx.HTTPError as e:
                if wait is None:
                    return uid, None, type(e).__name__
                time.sleep(wait)
        rows = [x for x in r.json().get("data", []) if at - 7200 <= x["timestamp"] <= at + 1]
        return uid, rows[-1]["price"] if rows else None, None

    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(ask, tokens.items()))
    failed = sum(e is not None for *_, e in got)
    if failed > 0.05 * len(got):
        raise RuntimeError(f"{failed} of {len(got)} price requests failed, too many for a fair test")
    return {uid: p for uid, p, _ in got if p is not None}


def run() -> dict:
    now = db.utcnow()
    start = pd.Timestamp(now - timedelta(days=DAYS)).normalize()
    with db.session_scope() as s:
        matches, rankings = store.load_history(s)
        algorithm = s.scalar(select(db.ModelVersion.algorithm).where(db.ModelVersion.is_active))
        first = dict(s.execute(select(db.Fixture.uid, db.Fixture.team_a_key)).all())
    d = walk_forward(matches, rankings, algorithm, start)
    link = {m.uid: (m.ids["polymarket"], m.key_a) for m in matches if "polymarket" in m.ids}

    tokens, http, lo = {}, Http(), start.to_pydatetime()
    while lo < now:
        hi = min(lo + timedelta(days=8), now)
        tokens |= polymarket.settled_tokens(http, lo, hi, now)
        lo = hi
    wanted = {link[u][0] for u in d.uid if u in link}
    prices = last_prices({u: t for u, t in tokens.items() if u in wanted})
    rows = []
    for r in d.itertuples():
        uid, key_a = link.get(r.uid, (None, None))
        if uid in prices and 0.03 <= prices[uid] <= 0.97:
            rows.append((r.day, r.p, prices[uid] if first[uid] == key_a else 1 - prices[uid], int(1 - r.y)))
    x = pd.DataFrame(rows, columns=["day", "p", "price", "winner"])
    log.info("%d matches with a prediction and a price", len(x))
    b = market.bets((r.day, r.p, r.price - HALF_SPREAD, r.price + HALF_SPREAD, FEE, r.winner) for r in x.itertuples())
    y = 1 - x.winner
    out = {"measured_on": str(now.date()), "from": str(x.day.min()), "to": str(x.day.max()), "matches": len(x), "algorithm": algorithm,
           "fee_rate": FEE, "half_spread": HALF_SPREAD, "model": summary(y, x.p), "market": summary(y, x.price),
           "difference": compare(y, x.p, x.price, x.day), "rows": market.record(b)}
    market.BACKTEST.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return out
