"""Public read-only API."""
from __future__ import annotations

import logging
import secrets
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from . import db, jobs, market, views
from .config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
TTL = 20.0
_cache: dict[str, tuple[float, dict]] = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    stop = threading.Event()
    if settings.run_scheduler:  # single-service deployments
        threading.Thread(target=jobs.forever, args=(stop,), daemon=True, name="scheduler").start()
    yield
    stop.set()


app = FastAPI(title="CS2 match predictions", version="1.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",")], allow_methods=["GET"])


def _cached(key: str, build) -> dict:
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < TTL:
        return hit[1]
    with db.session_scope() as s:
        value = build(s)
    if value is not None:
        if len(_cache) > 500:
            _cache.clear()
        _cache[key] = (time.monotonic(), value)
    return value


@app.get("/api/v1/slate")
def slate():
    return _cached("slate", views.slate)


@app.get("/api/v1/matches/{fixture_id}")
def match(fixture_id: int):
    found = _cached(f"match:{fixture_id}", lambda s: views.match_detail(s, fixture_id))
    if found is None:
        raise HTTPException(404, "No such match")
    return found


@app.get("/api/v1/history")
def history(limit: int = Query(500, ge=1, le=2000)):
    return _cached(f"history:{limit}", lambda s: views.history(s, limit))


@app.get("/api/v1/performance")
def performance():
    return _cached("performance", views.performance)


@app.get("/api/v1/market")
def model_vs_market():
    return _cached("market", market.view)


@app.get("/api/v1/status")
def status():
    return _cached("status", views.status)


@app.get("/api/v1/health")
def health(response: Response):
    """For uptime monitors: 503 when predictions have not been refreshed for a while."""
    with db.session_scope() as s:
        ok = views.is_healthy(s)
    response.status_code = 200 if ok else 503
    return {"healthy": ok}


@app.post("/api/v1/admin/cycle", status_code=202)
def trigger(authorization: str = Header("")):
    """Start an update now, for example from an external cron or webhook."""
    if not settings.admin_token:
        raise HTTPException(404)
    if not secrets.compare_digest(authorization.encode(), f"Bearer {settings.admin_token}".encode()):
        raise HTTPException(401, "Bad token")
    threading.Thread(target=jobs.cycle, daemon=True).start()
    return {"started": True}
