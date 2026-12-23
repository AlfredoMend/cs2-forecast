"""Write every API payload as a static JSON file, so the site can also run without an API server."""
from __future__ import annotations

import csv
import json
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select

from . import db, market, views


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    tmp.replace(path)


RECORD = ["prediction_id", "predicted_at", "start", "team_a", "team_b", "event", "best_of", "prob_a", "low", "high", "confidence", "model", "winner"]


def record(path: str | Path) -> dict:
    """Every published prediction as one CSV line, oldest first. Kept in version control it is a public, dated track record."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with db.session_scope() as s:
        rows = [[p.id, views._iso(p.created_at), views._iso(p.fixture_start_ts), f.team_a_name, f.team_b_name, f.event, f.best_of, round(p.prob_a, 4),
                 round(p.prob_a_low, 4), round(p.prob_a_high, 4), p.confidence, p.model_version,
                 {0: f.team_a_name, 1: f.team_b_name}.get(f.winner, "")]
                for p, f in s.execute(select(db.Prediction, db.Fixture).join(db.Fixture).where(db.Prediction.status == "ok").order_by(db.Prediction.id))]
    with path.open("w", newline="", encoding="utf-8") as out:
        csv.writer(out, lineterminator="\n").writerows([RECORD, *rows])
    return {"rows": len(rows)}


def write(target: str | Path) -> dict:
    target = Path(target)
    with db.session_scope() as s:
        for name, build in (("slate", views.slate), ("history", views.history), ("performance", views.performance), ("status", views.status),
                            ("market", market.view)):
            _write(target / f"{name}.json", build(s))
        recent = db.utcnow() - timedelta(days=30)
        ids = list(s.scalars(select(db.Prediction.fixture_id).join(db.Fixture).where(db.Fixture.start_ts > recent).distinct()))
        ids = sorted({*ids, *(m["id"] for m in views.slate(s)["matches"])})
        for i in ids:
            _write(target / "matches" / f"{i}.json", views.match_detail(s, i))
    return {"files": 5 + len(ids)}
