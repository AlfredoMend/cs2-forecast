"""Collection jobs: schedule feeds, bulk history, and the merge into one database."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from . import db, store
from .config import settings
from .http import Http, SourceError
from .merge import Aliases, date_vetoes, learn_from_results, learn_from_rosters, manual_aliases, merge
from .sources import kaggle, pandascore, polymarket, valve

log = logging.getLogger(__name__)
ARCHIVE_START = datetime(2025, 10, 1, tzinfo=timezone.utc)  # the schedule feed has no earlier matches


def refresh_fixtures(http: Http | None = None, since: datetime | None = None) -> dict:
    """Pull the slate and recent results. One failing feed never blocks the other."""
    http = http or Http()
    now = db.utcnow()
    end = now + timedelta(hours=settings.lookahead_hours + 24)
    report: dict = {}
    failures = []

    def polymarket_feed():
        start, windows = since or now - timedelta(days=3), []
        while start < end:
            windows.append((start, min(start + timedelta(days=15), end)))
            start = windows[-1][1]
        with ThreadPoolExecutor(4) as pool:  # the shared client still spaces all requests
            return [f for part in pool.map(lambda w: polymarket.fetch(http, *w, now), windows) for f in part]

    feeds = [("polymarket", settings.polymarket_enabled, polymarket_feed),
             ("pandascore", bool(settings.pandascore_token),
              lambda: pandascore.fetch(http, settings.pandascore_token, now - timedelta(days=3), end))]
    for name, enabled, load in feeds:
        with db.session_scope() as s:
            store.ensure_sources(s)
            if not enabled:
                store.mark_source(s, name, status="disabled")
                continue
            try:
                feed = load()
            except SourceError as e:
                log.error("%s failed: %s", name, e)
                store.mark_source(s, name, status="error", error=str(e))
                failures.append(f"{name}: {e}")
                continue
            unique = {f.uid: f for f in feed}
            report[name] = {"fetched": len(unique), **store.upsert_fixtures(s, list(unique.values()), store.load_aliases(s))}
            store.mark_source(s, name, status="ok", as_of=now, rows=len(unique))
    with db.session_scope() as s:
        report["expired"] = store.expire_fixtures(s)
    if failures and not any(isinstance(v, dict) for v in report.values()):
        raise SourceError("; ".join(failures))
    if failures:
        report["failures"] = failures
    return report


def refresh_history(http: Http | None = None, force: bool = False, check_remote: bool = True) -> dict:
    """Rebuild the merged history when a bulk feed published something new or matches have finished since."""
    http = http or Http()
    fetched, changed = {}, force
    jobs = {"kaggle_history": lambda: kaggle.fetch(http, kaggle.HISTORY), "kaggle_veto": lambda: kaggle.fetch(http, kaggle.VETO),
            "valve_vrs": lambda: valve.fetch(http)}
    paths = {"kaggle_history": kaggle.HISTORY.replace("/", "__") + ".zip", "kaggle_veto": kaggle.VETO.replace("/", "__") + ".zip",
             "valve_vrs": "valve_standings.tar.gz"}
    for name, get in jobs.items():
        cached = settings.raw_dir / paths[name]
        with db.session_scope() as s:
            store.ensure_sources(s)
            if not check_remote and cached.exists():
                fetched[name] = {"path": cached}
                continue
            try:
                fetched[name] = got = get()
                changed |= got["changed"]
                store.mark_source(s, name, status="ok", version=got["version"], as_of=got["updated"])
            except SourceError as e:
                log.error("%s failed: %s", name, e)
                store.mark_source(s, name, status="error", error=str(e))
                if cached.exists():  # keep working from the last good copy; its age stays visible on the status page
                    fetched[name] = {"path": cached}
    if "kaggle_history" not in fetched and "valve_vrs" not in fetched:
        raise SourceError("no history feed is available and nothing is cached")

    with db.session_scope() as s:
        finished = s.scalar(select(func.count()).select_from(db.Fixture).where(db.Fixture.status == "finished"))
        last = s.scalar(select(db.JobRun).where(db.JobRun.job == "history", db.JobRun.status == "ok").order_by(db.JobRun.id.desc()).limit(1))
        if not changed and last and (last.detail or {}).get("finished_fixtures") == finished:
            return {"skipped": "nothing new", "finished_fixtures": finished}
        feed = [r for f in s.scalars(select(db.Fixture).where(db.Fixture.status == "finished")) if (r := polymarket.to_raw(f))]

    detailed = kaggle.parse_history(fetched["kaggle_history"]["path"]) if "kaggle_history" in fetched else []
    vetoes = kaggle.parse_vetoes(fetched["kaggle_veto"]["path"]) if "kaggle_veto" in fetched else []
    official, rankings = valve.parse(fetched["valve_vrs"]["path"]) if "valve_vrs" in fetched else ([], [])
    aliases = Aliases(manual_aliases())
    learn_from_rosters(aliases, detailed, official)
    learn_from_results(aliases, feed, detailed + official)
    dated, veto_stats = date_vetoes(aliases, vetoes, detailed + official + feed)
    matches, stats = merge(aliases, detailed, official, feed, dated)
    now = db.utcnow()
    matches = [m for m in matches if m.ts <= now]
    for r in rankings:
        r["key"] = aliases.resolve(r["team"])
    with db.session_scope() as s:
        result = store.sync_history(s, matches, rankings)
        store.save_aliases(s, aliases)
        result["rekeyed_fixtures"] = store.rekey_fixtures(s, aliases)
        for name, rows in (("kaggle_history", detailed), ("kaggle_veto", dated), ("valve_vrs", official)):
            s.get(db.Source, name).rows = len(rows)
    return {**result, "finished_fixtures": finished, "aliases": len(aliases.table), "merge": stats, "vetoes": veto_stats}


