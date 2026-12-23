"""Prices, expected value, and the record of how such picks did."""
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from cs2ml import db, export, market, predict
from cs2ml.sources.polymarket import MarketQuote, parse_event
from test_pipeline import feed, put, shift
from test_sources import NOW, event

QUOTE = {"id": "9", "bestBid": 0.6, "bestAsk": 0.62, "feesEnabled": True, "feeSchedule": {"rate": 0.05, "exponent": 1}, "acceptingOrders": True, "liquidityNum": 1200.5}


def parsed(**over):
    e = event(slug="cs2-alpha-beta")
    e["markets"][0] |= QUOTE | over
    return parse_event(e, NOW)


def quote(bid, ask, fee=0.05):
    return MarketQuote("9", "slug", bid, ask, fee, 1000.0)


def test_quote_is_read_from_the_feed():
    assert parsed().quote == MarketQuote("9", "cs2-alpha-beta", 0.6, 0.62, 0.05, 1200.5)
    assert parsed(feesEnabled=False).quote.fee_rate == 0


@pytest.mark.parametrize("over", [{"bestBid": 0}, {"bestAsk": 1}, {"bestBid": None}, {"acceptingOrders": False}, {"bestAsk": 0.6},
                                  {"feeSchedule": {"rate": 0.05, "exponent": 2}}, {"feeSchedule": None}])
def test_unusable_quotes_are_dropped_but_the_match_stays(over):
    f = parsed(**over)
    assert f.status == "scheduled" and f.quote is None


def test_expected_value():
    assert market.cost(0.5, 0.05) == pytest.approx(0.5125)  # the documented example: $1.25 fee on 100 shares at $0.50
    side, price, ev = market.pick(0.70, 0.58, 0.60, 0.05)
    assert (side, price, ev) == (0, pytest.approx(0.612), pytest.approx(0.70 / 0.612 - 1))
    side, price, ev = market.pick(0.30, 0.40, 0.42, 0.05)  # the same bet seen from the other team
    assert (side, price, ev) == (1, pytest.approx(0.612), pytest.approx(0.70 / 0.612 - 1))
    assert market.pick(0.60, 0.59, 0.61, 0.05)[2] < 0  # agreeing with the market never pays, because of spread and fee


def test_record_pays_winners_and_picks_one_match_a_day():
    b = market.bets([("d1", 0.7, 0.49, 0.5, 0.0, 0), ("d1", 0.9, 0.49, 0.5, 0.0, 1), ("d2", 0.5, 0.49, 0.51, 0.05, 0)])
    assert list(b.ret[:2]) == [1.0, -1.0]
    every, _, _, daily = market.record(b)
    assert (every["n"], every["actual"], every["low"]) == (2, 0.0, None)  # the third match has no positive side
    assert (daily["n"], daily["actual"]) == (1, -1.0)  # the highest claim of the day is the one that lost


def test_price_stops_at_the_start_and_is_scored_with_the_prediction(ready, tmp_path):
    put(feed(quote=quote(0.40, 0.42)))
    predict.run_predictions()
    put(feed(quote=quote(0.50, 0.52)))
    shift("ps:1", start_ts=db.utcnow() - timedelta(minutes=5))
    put(feed(hours=-0.1, quote=quote(0.90, 0.92)))  # the feed is late to report the start
    with db.session_scope() as s:
        q = s.scalar(select(db.Quote))
        assert (q.bid, q.ask) == (0.50, 0.52)
        q.quoted_at = db.utcnow() - timedelta(hours=1)
        assert market.live(s) == {"matches": 0, "since": None, "rows": []}
    # The prediction was made before the original start; put the start back after it, then finish the match.
    shift("ps:1", start_ts=db.utcnow() + timedelta(seconds=1), status="finished", winner=0, score_a=2, score_b=0)
    assert predict.settle() == {"settled": 1}
    with db.session_scope() as s:
        seen = market.live(s)
    assert seen["matches"] == 1 and seen["rows"][0]["actual"] == pytest.approx(1 / market.cost(0.52, 0.05) - 1, abs=1e-4)
    export.write(tmp_path)
    assert json.loads((tmp_path / "market.json").read_text())["live"]["matches"] == 1


def test_prices_never_reach_the_model(ready):
    put(feed(quote=quote(0.05, 0.06)), feed("ps:2", quote=quote(0.94, 0.95)))
    predict.run_predictions()
    with db.session_scope() as s:
        a, b = s.scalars(select(db.Prediction).order_by(db.Prediction.id))
        assert a.prob_a == b.prob_a and a.features == b.features


def test_published_backtest_is_complete():
    r = json.loads(market.BACKTEST.read_text(encoding="utf-8"))
    assert r["matches"] > 1000 and [x["rule"] for x in r["rows"]] == [n for n, _ in market.RULES] + [market.DAILY]
