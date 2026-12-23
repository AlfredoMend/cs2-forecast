"""Background jobs. One cycle: schedule -> results -> history -> (re)train -> settle -> predict -> export."""
from __future__ import annotations

import logging
import threading
import time
import traceback
from datetime import timedelta

from sqlalchemy import func, select, update

from . import db, export, ingest, predict, train
from .config import settings
from .http import Http

log = logging.getLogger(__name__)
_busy = threading.Lock()
RETRY_WAIT = 20


def run(name: str, fn, attempts: int = 2):
    """Run one job with a recorded outcome. Returns its result, or None when every attempt failed."""
    for attempt in range(1, attempts + 1):
        with db.session_scope() as s:
            row = db.JobRun(job=name, started_at=db.utcnow(), status="running")
            s.add(row)
            s.flush()
            run_id = row.id
        started = time.monotonic()
        try:
            result, error = fn(), None
        except Exception:  # noqa: BLE001 - a job must never take the worker down
            result, error = None, traceback.format_exc()
        with db.session_scope() as s:
            row = s.get(db.JobRun, run_id)
            row.finished_at, row.status, row.error, row.detail = db.utcnow(), "error" if error else "ok", error, result
        if error is None:
            log.info("job %s ok in %.1fs: %s", name, time.monotonic() - started, result)
            return result
        log.error("job %s failed (attempt %d of %d)\n%s", name, attempt, attempts, error)
        if attempt < attempts:
            time.sleep(RETRY_WAIT)
    return None


def _bulk_check_due() -> bool:
    with db.session_scope() as s:
        last = s.scalar(select(func.max(db.Source.last_checked_at)).where(db.Source.name.in_(("kaggle_history", "valve_vrs"))))
    return last is None or db.utcnow() - last > timedelta(hours=settings.history_refresh_hours)


def cycle(export_dir=None) -> dict:
    """Every step runs even if an earlier one failed, always on the last good data."""
    if not _busy.acquire(blocking=False):
        return {"skipped": "a cycle is already running"}
    try:
        with db.session_scope() as s:  # left over from a crash or a restart
            s.execute(update(db.JobRun).where(db.JobRun.status == "running").values(status="error", finished_at=db.utcnow(), error="interrupted"))
            empty = s.scalar(select(func.count()).select_from(db.Fixture)) == 0
        http = Http()
        out = {"fixtures": run("fixtures", lambda: ingest.refresh_fixtures(http, since=ingest.ARCHIVE_START if empty else None))}
        check = _bulk_check_due()
        out["history"] = run("history", lambda: ingest.refresh_history(http, check_remote=check))
        if not predict.model_ready() or train.due():
            out["train"] = run("train", train.train, attempts=1)
        out["settle"] = run("settle", predict.settle)
        out["predict"] = run("predict", predict.run_predictions)
        with db.session_scope() as s:  # keep the log bounded
            old = db.utcnow() - timedelta(days=30)
            for row in s.scalars(select(db.JobRun).where(db.JobRun.started_at < old).limit(500)):
                s.delete(row)
        if export_dir:
            out["export"] = run("export", lambda: export.write(export_dir))
        return out
    finally:
        _busy.release()


def forever(stop: threading.Event | None = None) -> None:
    stop = stop or threading.Event()
    while not stop.is_set():
        started = time.monotonic()
        try:
            cycle()
        except Exception:  # noqa: BLE001 - for example the database being briefly unreachable
            log.exception("cycle failed")
        stop.wait(max(30.0, settings.refresh_minutes * 60 - (time.monotonic() - started)))
