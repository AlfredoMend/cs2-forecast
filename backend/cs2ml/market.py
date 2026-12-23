"""Model versus market: what a prediction would be worth at Polymarket's prices, and how such picks have really done.

Prices are never a model input. "Expected value" here is the model's own claim: it assumes the model is right and the
market is wrong, which past results do not support. The record is therefore always shown next to the ranking.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import db

BACKTEST = Path(__file__).with_name("market_backtest.json")
RULES = [("Every pick with positive expected value", 0.0), ("Expected value above 10%", 0.10), ("Expected value above 20%", 0.20)]
DAILY = "Highest expected value of each day"
MIN_FOR_RANGE = 30


def cost(ask: float, fee: float) -> float:
    """Price of one share that pays 1 if the team wins, including the documented taker fee: rate * p * (1 - p)."""
    return ask + fee * ask * (1 - ask)


def pick(p: float, bid: float, ask: float, fee: float) -> tuple[int, float, float]:
    """(side, cost, expected value per unit staked) of the better side. Buying team B costs one minus the bid for team A."""
    a, b = cost(ask, fee), cost(1 - bid, fee)
    ev_a, ev_b = p / a - 1, (1 - p) / b - 1
    return (0, a, ev_a) if ev_a >= ev_b else (1, b, ev_b)


def bets(rows) -> pd.DataFrame:
    """One unit on the better side of every match. rows: (day, p, bid, ask, fee, winner)."""
    out = []
    for day, p, bid, ask, fee, winner in rows:
        side, price, ev = pick(p, bid, ask, fee)
        out.append((day, ev, (1 / price if side == winner else 0.0) - 1))
    return pd.DataFrame(out, columns=["day", "ev", "ret"])


def record(b: pd.DataFrame) -> list[dict]:
    """What the model expected against what came back, for simple rules and for the top pick of each day."""
    positive = b[b.ev > 0]
    groups = [(name, b[b.ev > limit]) for name, limit in RULES] + [(DAILY, positive.sort_values("ev").groupby("day").tail(1))]
    out = []
    for name, g in groups:
        row = {"rule": name, "n": len(g), "expected": None, "actual": None, "low": None, "high": None}
        if len(g):
            row |= {"expected": round(float(g.ev.mean()), 4), "actual": round(float(g.ret.mean()), 4)}
        if len(g) >= MIN_FOR_RANGE:  # whole days are resampled, because results on one day are not independent
            d = g.groupby("day").ret.agg(["sum", "count"]).to_numpy()
            i = np.random.default_rng(1).integers(0, len(d), (4000, len(d)))
            boots = d[i, 0].sum(1) / d[i, 1].sum(1)
            row |= {"low": round(float(np.quantile(boots, 0.025)), 4), "high": round(float(np.quantile(boots, 0.975)), 4)}
        out.append(row)
    return out


def live(s: Session) -> dict:
    """Published predictions against the last price stored before each match started."""
    q = (select(db.Fixture.start_ts, db.Prediction.prob_a, db.Quote.bid, db.Quote.ask, db.Quote.fee_rate, db.PredictionResult.winner)
         .join(db.PredictionResult, db.PredictionResult.fixture_id == db.Fixture.id)
         .join(db.Prediction, db.Prediction.id == db.PredictionResult.prediction_id)
         .join(db.Quote, db.Quote.fixture_id == db.Fixture.id).where(db.Quote.quoted_at < db.Fixture.start_ts).order_by(db.Fixture.start_ts))
    rows = [(r[0].date(), *r[1:]) for r in s.execute(q)]
    return {"matches": len(rows), "since": str(rows[0][0]) if rows else None, "rows": record(bets(rows)) if rows else []}


def view(s: Session) -> dict:
    return {"generated_at": db.utcnow().isoformat().replace("+00:00", "Z"), "live": live(s),
            "backtest": json.loads(BACKTEST.read_text(encoding="utf-8")) if BACKTEST.exists() else None}
