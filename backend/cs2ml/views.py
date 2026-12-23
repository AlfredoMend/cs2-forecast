"""JSON payloads. The API serves them live and the exporter writes the same shapes to disk."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import db
from .config import settings
from .evaluation import by_category, calibration, compare, summary

TIERS = {1: "S", 2: "A", 3: "B", 4: "C", 5: "D"}


def _iso(t: datetime | None) -> str | None:
    return t.isoformat().replace("+00:00", "Z") if t else None


def _r(x, n=4):
    return None if x is None else round(x, n)


def _prediction(p: db.Prediction | None, full: bool = False) -> dict | None:
    if p is None:
        return None
    out = {"id": p.id, "status": p.status, "reason": p.reason, "created_at": _iso(p.created_at), "data_as_of": _iso(p.data_as_of),
           "model_version": p.model_version, "trigger": p.trigger}
    if p.status == "ok":
        a = _r(p.prob_a)
        out |= {"prob_a": a, "prob_b": _r(1 - a), "low": _r(p.prob_a_low), "high": _r(p.prob_a_high), "pick": "a" if p.prob_a >= 0.5 else "b",
                "category": p.category, "confidence": p.confidence, "confidence_score": p.confidence_score,
                "top_factors": [{"name": f["name"], "favors": f["favors"]} for f in (p.factors or [])[:3]]}
        if full:
            analysis = {k: v for k, v in (p.analysis or {}).items() if k != "fingerprint"}
            out |= {"factors": p.factors, "analysis": analysis}
    return out


def _card(f: db.Fixture, p: db.Prediction | None, full: bool = False, quote: db.Quote | None = None) -> dict:
    moved = f.original_start_ts is not None and abs(f.start_ts - f.original_start_ts) >= timedelta(minutes=30)
    return {"id": f.id, "start": _iso(f.start_ts), "rescheduled_from": _iso(f.original_start_ts) if moved else None, "status": f.status,
            "event": f.event, "stage": f.stage, "tier": TIERS.get(f.tier), "best_of": f.best_of, "team_a": {"name": f.team_a_name, "logo": f.logo_a},
            "team_b": {"name": f.team_b_name, "logo": f.logo_b}, "score_a": f.score_a, "score_b": f.score_b, "map_scores": f.map_scores,
            "winner": None if f.winner is None else "ab"[f.winner], "source": f.source, "updated_at": _iso(f.updated_at),
            "prediction": _prediction(p, full),
            "market": quote and {"id": quote.market_id, "slug": quote.slug, "bid": quote.bid, "ask": quote.ask, "fee_rate": quote.fee_rate,
                                 "liquidity": round(quote.liquidity), "as_of": _iso(quote.quoted_at)}}


def _final_predictions(s: Session, fixtures: list[db.Fixture]) -> dict[int, db.Prediction]:
    """Latest snapshot per fixture that was made before the match started."""
    out: dict[int, db.Prediction] = {}
    starts = {f.id: f.start_ts for f in fixtures}
    ids = list(starts)
    for i in range(0, len(ids), 500):
        for p in s.scalars(select(db.Prediction).where(db.Prediction.fixture_id.in_(ids[i:i + 500])).order_by(db.Prediction.id)):
            if p.created_at < starts[p.fixture_id]:
                out[p.fixture_id] = p
    return out


def slate(s: Session) -> dict:
    now = db.utcnow()
    rows = list(s.scalars(select(db.Fixture).where(
        db.Fixture.status.in_(("scheduled", "live", "postponed")), db.Fixture.start_ts > now - timedelta(hours=12),
        db.Fixture.start_ts < now + timedelta(hours=settings.lookahead_hours)).order_by(db.Fixture.start_ts, db.Fixture.id)))
    preds = _final_predictions(s, rows)
    quotes = {q.fixture_id: q for q in s.scalars(select(db.Quote).where(db.Quote.fixture_id.in_([f.id for f in rows])))}
    feeds = [x.last_success_at for x in s.scalars(select(db.Source).where(db.Source.name.in_(("polymarket", "pandascore")))) if x.last_success_at]
    active = s.scalar(select(db.ModelVersion.version).where(db.ModelVersion.is_active))
    return {"generated_at": _iso(now), "schedule_as_of": _iso(max(feeds, default=None)), "history_as_of": _iso(s.scalar(
        select(func.max(db.Match.available_ts)))), "model_version": active, "refresh_minutes": settings.refresh_minutes,
        "matches": [_card(f, preds.get(f.id), quote=quotes.get(f.id)) for f in rows]}


def match_detail(s: Session, fixture_id: int) -> dict | None:
    f = s.get(db.Fixture, fixture_id)
    if f is None:
        return None
    snaps = list(s.scalars(select(db.Prediction).where(db.Prediction.fixture_id == f.id).order_by(db.Prediction.id)))
    final = _final_predictions(s, [f]).get(f.id)
    result = s.get(db.PredictionResult, f.id)
    keys = {t.key: t.id for t in s.scalars(select(db.Team).where(db.Team.key.in_((f.team_a_key, f.team_b_key))))}
    moves = {}
    for side, key in (("a", f.team_a_key), ("b", f.team_b_key)):
        rows = s.scalars(select(db.RosterChange).where(db.RosterChange.team_id == keys.get(key)).order_by(db.RosterChange.effective_ts.desc()).limit(3))
        moves[side] = [{"date": _iso(r.effective_ts), "in": r.players_in, "out": r.players_out} for r in rows] if key in keys else []
    return _card(f, final, full=True, quote=s.get(db.Quote, f.id)) | {
        "roster_changes": moves,
        "snapshots": [{"created_at": _iso(p.created_at), "status": p.status, "prob_a": _r(p.prob_a), "low": _r(p.prob_a_low), "high": _r(p.prob_a_high),
                       "confidence": p.confidence, "trigger": p.trigger, "model_version": p.model_version, "reason": p.reason} for p in snaps],
        "result": result and {"correct": result.correct, "log_loss": _r(result.log_loss), "brier": _r(result.brier), "settled_at": _iso(result.settled_at)}}


def _settled(s: Session, limit: int | None = None):
    q = (select(db.PredictionResult, db.Prediction, db.Fixture).join(db.Prediction, db.Prediction.id == db.PredictionResult.prediction_id)
         .join(db.Fixture, db.Fixture.id == db.PredictionResult.fixture_id).order_by(db.Fixture.start_ts.desc()))
    return s.execute(q.limit(limit) if limit else q).all()


def history(s: Session, limit: int = 500) -> dict:
    since = db.utcnow() - timedelta(days=7)
    results = list(s.scalars(select(db.Fixture).where(db.Fixture.status.in_(("finished", "cancelled", "unknown")), db.Fixture.start_ts > since)
                             .order_by(db.Fixture.start_ts.desc()).limit(200)))
    preds = _final_predictions(s, results)
    report = s.scalar(select(db.ModelVersion.report).where(db.ModelVersion.is_active)) or {}
    return {"generated_at": _iso(db.utcnow()),
            "predictions": [_card(f, p) | {"correct": r.correct} for r, p, f in _settled(s, limit)],
            "recent_results": [_card(f, preds.get(f.id)) for f in results],
            "backtest": list(reversed(report.get("test_predictions", [])))}


def performance(s: Session) -> dict:
    now, rows = db.utcnow(), _settled(s)

    def block(sel) -> dict:
        y, p = [1 - r.winner for r, _, _ in sel], [x.prob_a for _, x, _ in sel]
        return summary(y, p)

    live = {"overall": block(rows), "last_7_days": block([r for r in rows if r[2].start_ts > now - timedelta(days=7)]),
            "last_30_days": block([r for r in rows if r[2].start_ts > now - timedelta(days=30)]), "by_category": [], "calibration": [],
            "market": None, "since": _iso(min((r[1].created_at for r in rows), default=None))}
    if rows:
        y, p = [1 - r.winner for r, _, _ in rows], [x.prob_a for _, x, _ in rows]
        live["by_category"], live["calibration"] = by_category(y, p), calibration(y, p)
        priced = [(1 - r.winner, x.prob_a, x.market_prob_a, f.start_ts.date()) for r, x, f in rows if x.market_prob_a is not None]
        if len(priced) >= 30:
            my, mp, mk, day = zip(*priced)
            live["market"] = {"model": summary(my, mp), "market": summary(my, mk), "difference": compare(my, mp, mk, day)}
    versions = list(s.scalars(select(db.ModelVersion).order_by(db.ModelVersion.created_at.desc())))
    active = next((v for v in versions if v.is_active), None)
    per_version = defaultdict(list)
    for r in rows:
        per_version[r[1].model_version].append(r)
    report = {k: v for k, v in (active.report if active else {}).items() if k != "test_predictions"}
    return {"generated_at": _iso(now), "live": live, "backtest": report or None, "models": [
        {"version": v.version, "algorithm": v.algorithm, "created_at": _iso(v.created_at), "active": v.is_active, "n_train": v.n_train,
         "train_end": _iso(v.train_end), "test": next((c["test"] for c in v.report["candidates"] if c["model"] == v.report["chosen"]), None),
         "live": block(per_version[v.version])} for v in versions[:20]]}


STALE_AFTER = {"polymarket": timedelta(hours=2), "pandascore": timedelta(hours=2), "kaggle_history": timedelta(days=14),
               "kaggle_veto": timedelta(days=60), "valve_vrs": timedelta(days=45)}


def status(s: Session) -> dict:
    now = db.utcnow()
    sources = []
    for x in s.scalars(select(db.Source).order_by(db.Source.name)):
        stale = x.status != "disabled" and (x.data_as_of is None or now - x.data_as_of > STALE_AFTER.get(x.name, timedelta(days=30)))
        sources.append({"name": x.name, "title": x.title, "url": x.url, "licence": x.licence, "role": x.role, "status": x.status, "stale": stale,
                        "last_checked_at": _iso(x.last_checked_at), "last_success_at": _iso(x.last_success_at), "data_as_of": _iso(x.data_as_of),
                        "version": x.version, "rows": x.rows, "error": x.error})
    jobs = {}
    for name in s.scalars(select(db.JobRun.job).distinct()):
        last = s.scalar(select(db.JobRun).where(db.JobRun.job == name).order_by(db.JobRun.id.desc()).limit(1))
        good = s.scalar(select(func.max(db.JobRun.finished_at)).where(db.JobRun.job == name, db.JobRun.status == "ok"))
        jobs[name] = {"status": last.status, "started_at": _iso(last.started_at), "finished_at": _iso(last.finished_at), "last_success_at": _iso(good),
                      "error": last.error and last.error.splitlines()[-1][:300]}
    count = lambda t: s.scalar(select(func.count()).select_from(t))  # noqa: E731
    moves = s.execute(select(db.RosterChange, db.Team.name).join(db.Team).order_by(db.RosterChange.effective_ts.desc()).limit(12)).all()
    return {"generated_at": _iso(now), "healthy": is_healthy(s), "sources": sources, "jobs": jobs,
            "counts": {"matches": count(db.Match), "maps": count(db.MatchMap), "teams": count(db.Team), "players": count(db.Player),
                       "player_stat_lines": count(db.MatchPlayer), "fixtures": count(db.Fixture), "predictions": count(db.Prediction),
                       "settled": count(db.PredictionResult)},
            "roster_changes": [{"team": n, "date": _iso(r.effective_ts), "in": r.players_in, "out": r.players_out} for r, n in moves]}


def is_healthy(s: Session) -> bool:
    good = s.scalar(select(func.max(db.JobRun.finished_at)).where(db.JobRun.job == "predict", db.JobRun.status == "ok"))
    return good is not None and db.utcnow() - good < timedelta(minutes=max(90, 4 * settings.refresh_minutes))
