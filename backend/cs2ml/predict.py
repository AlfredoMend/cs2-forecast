"""Live predictions: score upcoming fixtures, explain them, and store append-only snapshots."""
from __future__ import annotations

import hashlib
import json
import logging
import math
from datetime import datetime, timedelta, timezone

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import select

from . import db, store
from .confidence import confidence, evidence, rating_noise
from .config import settings
from .evaluation import category, losses
from .features import Engine, replay
from .merge import EXHIBITION
from .models import D_COLS, FEATURES, expit, logit
from .train import GROUPS

log = logging.getLogger(__name__)
MOVE = 0.01  # a new snapshot is stored when the probability moves at least this much


def load_model(s) -> tuple[db.ModelVersion, dict] | None:
    row = s.scalar(select(db.ModelVersion).where(db.ModelVersion.is_active))
    if row is None:
        return None
    path = settings.model_dir / row.artifact
    if not path.exists():  # fresh container: restore the file from the database
        stored = s.get(db.ModelArtifact, row.version)
        if stored is None:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(stored.data)
    return row, joblib.load(path)  # only files written by our own training job


def model_ready() -> bool:
    """False when there is no model yet, it was trained on other inputs, or its file is gone or cannot be read."""
    try:
        with db.session_scope() as s:
            found = load_model(s)
            return found is not None and found[1]["predictor"].meta.get("features") == FEATURES
    except Exception:  # noqa: BLE001 - whatever is wrong with the file, the cure is to train a new one
        log.exception("the active model cannot be loaded")
        return False


def _pct(x) -> str:
    return f"{100 * x:.0f}%"


def _num(x, digits=2):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), digits)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _evidence_text(group: str, a: dict, b: dict, na: str, nb: str, ctx: dict) -> str | None:
    """One plain sentence of real numbers behind a factor. None when the numbers are missing."""
    if group == "Opponent-adjusted strength":
        x, y = ctx["strength"]
        return f"Strength rating {x:.0f} for {na}, {y:.0f} for {nb}"
    if group == "Recent form":
        parts = []
        for days in ("30", "90"):
            x, y = a["form"][days + "d"], b["form"][days + "d"]
            if x["n"] or y["n"]:
                parts.append(f"last {days} days: {na} {x['wins']} of {x['n']} won ({x['expected']:.1f} expected), {nb} {y['wins']} of {y['n']} ({y['expected']:.1f} expected)")
        return "L" + "; ".join(parts)[1:] if parts else None
    if group == "Map pool" and ctx["maps"]:
        best = max(ctx["maps"], key=lambda r: r["prob_a"])
        worst = min(ctx["maps"], key=lambda r: r["prob_a"])
        return f"Best map for {na}: {best['map']} ({_pct(best['prob_a'])}); for {nb}: {worst['map']} ({_pct(1 - worst['prob_a'])})"
    if group == "Player performance" and a["p_rating"] == a["p_rating"] and b["p_rating"] == b["p_rating"]:
        return f"Average estimated player rating {a['p_rating']:.2f} vs {b['p_rating']:.2f}"
    if group == "Valve ranking" and a["vrs_rank"] == a["vrs_rank"] and b["vrs_rank"] == b["vrs_rank"]:
        return f"Valve ranking #{a['vrs_rank']:.0f} vs #{b['vrs_rank']:.0f}"
    if group == "Schedule and rest":
        return f"Days since last match: {a['rest_days']:.0f} vs {b['rest_days']:.0f}; matches in 30 days: {a['load30']} vs {b['load30']}"
    if group == "Current roster":
        if not a["lineup"] and not b["lineup"]:
            return None
        if not a["lineup"] or not b["lineup"]:
            known, other, v = (nb, na, b) if not a["lineup"] else (na, nb, a)
            return f"The five current {known} players rate {1500 + v['roster']:.0f}; no recent published lineup for {other}, so it counts as average (1500)"
        text = f"Rating of the five current players {1500 + a['roster']:.0f} vs {1500 + b['roster']:.0f}"
        return text + (f"; new players: {a['new_faces']} vs {b['new_faces']}" if a["new_faces"] or b["new_faces"] else "")
    if group == "Head-to-head" and ctx["h2h"]["n"]:
        return f"{ctx['h2h']['n']} meetings in the last 18 months"
    return None


def _team_block(engine: Engine, key: str, view: dict, ts: float) -> dict:
    t = engine.teams[key]
    recs = [r for r in reversed(t.recs)][:10]
    lineup = view["lineup"]
    played = {w for w, r in t.lineups if r == lineup} if lineup else set()
    same = [r for r in t.recs if r.ts in played]

    def form(rows):
        return {"n": len(rows), "wins": sum(r.won for r in rows), "expected": _num(sum(r.exp for r in rows), 2)}

    players = []
    for k in lineup or ():
        st = engine.players.get(k)
        if st is None:
            players.append({"nick": k, "maps": 0})
            continue
        lines = [x for x in st.lines if ts - x[0] < 200 * 86400]
        avg = (lambda i, rows=lines: _num(sum(x[i] for x in rows) / len(rows), 2)) if lines else (lambda i: None)
        recent = lines[-5:]
        players.append({"nick": st.nick, "matches": len(lines), "rating": avg(1), "kd": avg(2), "adr": avg(3), "kast": avg(4), "kpr": avg(5),
                        "recent_rating": _num(sum(x[1] for x in recent) / len(recent)) if len(recent) >= 3 else None,
                        "last_stats": _iso(lines[-1][0]) if lines else None, "elo": round(st.elo)})
    return {
        "matches_known": t.n, "win_rate": _num(t.wins / t.n, 3) if t.n else None, "elo": round(t.elo), "glicko": round(t.rating),
        "strength": round(1500 + view["class"] * 0.65 + view["shape"] * 0.35), "vrs_rank": _num(view["vrs_rank"], 0),
        "vrs_points": _num(view["vrs_points"], 0), "vrs_as_of": _iso(t.vrs[0] - 86400) if t.vrs else None,
        "form": {"30d": form([r for r in t.recs if ts - r.ts <= 30 * 86400]), "90d": form([r for r in t.recs if ts - r.ts <= 90 * 86400]),
                 "10": form(list(t.recs)[-10:])},
        "vs_top30": {"n": view["n_top"], "wins": sum(r.won for r in t.recs if r.opp_elo >= engine.top_elo and ts - r.ts < 270 * 86400)},
        "opponent_strength": round(view["opp_strength"]), "consistency": _num(-view["consistency"], 3),
        "last_match": _iso(t.last_ts), "days_idle": _num(view["inactive_days"], 1), "matches_30d": view["load30"], "matches_7d": view["load7"],
        "lineup": {"players": players, "seen": _iso(max(played)) if played else None, "new_faces": view["new_faces"],
                   "rating": round(1500 + view["roster"]), "together": form(same)} if lineup else None,
        "recent": [{"date": _iso(r.ts), "opponent": engine.teams[r.opp].name, "won": bool(r.won), "score": list(r.score) if r.score else None,
                    "best_of": r.bo, "event": r.event, "expected": _num(r.exp, 3)} for r in recs]}


def analyse(engine: Engine, bundle: dict, f: db.Fixture, now: datetime) -> dict:
    """Prediction for one fixture. Pure: reads the engine, writes nothing."""
    exhibition = EXHIBITION.search(f"{f.event or ''} {f.stage or ''}")
    ka, kb = f.team_a_key, f.team_b_key
    problems = []
    if exhibition:
        problems.append("Show match, not professional competition")
    else:
        for key, name in ((ka, f.team_a_name), (kb, f.team_b_name)):
            t = engine.teams.get(key)
            if t is None or t.n < settings.min_team_matches:
                n = t.n if t else 0
                problems.append(f"Only {n} rated match{'' if n == 1 else 'es'} on record for {name}")
            elif (now.timestamp() - t.last_ts) / 86400 > settings.stale_days:
                problems.append(f"{name} has no recorded match in the last {settings.stale_days} days")
    if f.best_of is None and not problems:
        problems.append("Match format is not known yet")
    if problems:
        return {"status": "unavailable", "reason": "; ".join(problems), "fingerprint": ["unavailable", *problems]}

    ts = f.start_ts.timestamp()
    feats, views = engine.features(ka, kb, f.start_ts, f.best_of, f.roster_a, f.roster_b)
    va, vb, model = views["a"], views["b"], bundle["predictor"]
    ev = evidence(va, vb)
    X = pd.DataFrame([feats | ev])
    member = model.member_logits(X)[0] * model.temperature
    p = float(expit(member.mean()))
    boots = np.array([b.logits(X)[0] for b in bundle["boots"]]) * model.temperature
    sd = float(np.sqrt(boots.std() ** 2 + (member.std() if len(member) > 1 else 0.0) ** 2 + rating_noise(model.explainer, X)[0] ** 2))
    conf = confidence(p, sd, ev)

    rows, series = engine.map_table(ka, kb, ts, f.best_of)
    maps = [{"map": r["map"], "prob_a": _num(r["p"], 3), "play": _num(min(1.0, r["play"]), 3),
             **{f"{side}_{k}": v for side, st in (("a", r["xa"]), ("b", r["xb"])) for k, v in
                (("played", st.total), ("wins", st.total_wins), ("recent_wins", sum(x[1] for x in st.recent)), ("recent_n", len(st.recent)))}}
            for r in rows]
    a, b = _team_block(engine, ka, va, ts), _team_block(engine, kb, vb, ts)
    first = ka < kb
    meetings = [{"date": _iso(t), "a_won": bool(won == first), "maps": [
        {"map": x.name, "a": x.rounds_a if first else x.rounds_b, "b": x.rounds_b if first else x.rounds_a} for x in ms]}
        for t, won, _, _, ms in reversed(engine.h2h.get(tuple(sorted((ka, kb))), ()))][:10]

    # Group contributions come from the sign-constrained explainer, rescaled to add up to the deployed probability.
    raw = model.explainer.contributions(X)[0]
    parts = {g: float(sum(raw[D_COLS.index(c)] for c in cols)) for g, cols in GROUPS.items()}
    z, total = float(logit(p)), sum(parts.values())
    scale = z / total if total and 0.4 <= z / total <= 2.0 else 1.0
    ctx = {"strength": (a["strength"], b["strength"]), "maps": maps, "h2h": views["h2h"]}
    for v, blk in ((va, a), (vb, b)):
        v["form"] = blk["form"]
    factors = []
    for g, c in sorted(parts.items(), key=lambda kv: -abs(kv[1])):
        effect = p - float(expit(z - c * scale))
        if abs(effect) >= 0.004 and (text := _evidence_text(g, va, vb, f.team_a_name, f.team_b_name, ctx)):
            factors.append({"name": g, "favors": "a" if effect > 0 else "b", "effect": _num(abs(effect), 4), "evidence": text})

    def last(key):
        t = engine.teams[key]
        return [t.n, round(t.last_ts), list(engine.lineup(t, ts) or ()), t.vrs and t.vrs[0], sum(len(engine.players[k].lines) for k in
                engine.lineup(t, ts) or () if k in engine.players)]

    return {
        "status": "ok", "prob_a": p, "low": conf["low"], "high": conf["high"], "confidence": conf["level"], "confidence_score": conf["score"],
        "category": category(p), "factors": factors, "features": {k: _num(v, 5) for k, v in feats.items()},
        "analysis": {"team_a": a, "team_b": b, "maps": sorted(maps, key=lambda r: -r["play"]), "meetings": meetings,
                     "breakdown": {**{m: _num(float(expit(x)), 4) for m, x in zip(model.members, member)},
                                   "elo_only": _num(1 / (1 + 10 ** (-(va["elo"] - vb["elo"]) / 400)), 4), "map_simulation": _num(series, 4)},
                     "confidence_notes": conf["notes"], "lineup_source": "feed" if f.roster_a and f.roster_b else "last published lineup"},
        "fingerprint": ["ok", f.best_of, ka, last(ka), kb, last(kb)]}


def _why(old: db.Prediction | None, new: dict, version: str, f: db.Fixture) -> str | None:
    """Reason to store another snapshot, or None when nothing meaningful changed."""
    if old is None:
        return "First prediction"
    if new["status"] != old.status:
        return "Enough data now" if new["status"] == "ok" else "Data no longer sufficient"
    if new["status"] == "unavailable":
        return None if new["reason"] == old.reason else "Data situation changed"
    if old.model_version != version:
        return "Model retrained"
    if abs(old.fixture_start_ts - f.start_ts) >= timedelta(hours=12):
        return "Match rescheduled"
    was, now = (old.analysis or {}).get("fingerprint"), new["fingerprint"]
    if was and was != now:
        reasons = []
        if was[1] != now[1]:
            reasons.append("format changed")
        for i, name in ((3, f.team_a_name), (5, f.team_b_name)):
            if was[i][:2] != now[i][:2]:
                reasons.append(f"new result for {name}")
            elif was[i][2] != now[i][2]:
                reasons.append(f"lineup change at {name}")
            elif was[i][3] != now[i][3]:
                reasons.append("new Valve ranking")
            elif was[i][4] != now[i][4]:
                reasons.append(f"new player statistics for {name}")
        text = ", ".join(dict.fromkeys(reasons))
        return (text[0].upper() + text[1:]) if text else "Inputs changed"
    if abs(new["prob_a"] - old.prob_a) >= MOVE:
        return "Results of other teams moved the ratings"
    return None


def run_predictions() -> dict:
    now = db.utcnow()
    with db.session_scope() as s:
        loaded = load_model(s)
        if loaded is None:
            raise RuntimeError("no trained model yet: run the train job first")
        version, bundle = loaded[0].version, loaded[1]
        fixtures = list(s.scalars(select(db.Fixture).where(db.Fixture.status == "scheduled", db.Fixture.start_ts > now,
                                                           db.Fixture.start_ts < now + timedelta(hours=settings.lookahead_hours))))
        if not fixtures:
            return {"upcoming": 0, "stored": 0}
        matches, rankings = store.load_history(s)
        engine = replay(matches, rankings, bundle["elo_params"], until=now)
        as_of = max((m.available_ts for m in matches if m.available_ts <= now), default=None)
        latest: dict[int, db.Prediction] = {}
        for row in s.scalars(select(db.Prediction).where(db.Prediction.fixture_id.in_([f.id for f in fixtures])).order_by(db.Prediction.id)):
            latest[row.fixture_id] = row
        stored = unavailable = 0
        for f in fixtures:
            r = analyse(engine, bundle, f, now)
            r["fingerprint"] = json.loads(json.dumps(r["fingerprint"]))
            unavailable += r["status"] != "ok"
            why = _why(latest.get(f.id), r, version, f)
            if why is None or db.utcnow() >= f.start_ts:  # never write a "pre-match" prediction after the start
                continue
            digest = hashlib.sha1(json.dumps([version, r["fingerprint"], r.get("features")], sort_keys=True).encode()).hexdigest()
            row = db.Prediction(fixture_id=f.id, created_at=db.utcnow(), fixture_start_ts=f.start_ts, model_version=version,
                                status=r["status"], reason=r.get("reason"), input_hash=digest, trigger=why[:200], data_as_of=as_of,
                                market_prob_a=f.market_prob_a)
            if r["status"] == "ok":
                row.prob_a, row.prob_b = r["prob_a"], 1 - r["prob_a"]
                row.prob_a_low, row.prob_a_high = r["low"], r["high"]
                row.category, row.confidence, row.confidence_score = r["category"], r["confidence"], r["confidence_score"]
                row.factors, row.features = r["factors"], r["features"]
                row.analysis = r["analysis"] | {"fingerprint": r["fingerprint"]}
            s.add(row)
            stored += 1
        return {"upcoming": len(fixtures), "stored": stored, "unavailable": unavailable}


def settle() -> dict:
    """Score the last snapshot made before the match actually started. Predictions themselves are never touched."""
    settled = 0
    with db.session_scope() as s:
        for r, f in s.execute(select(db.PredictionResult, db.Fixture).join(db.Fixture).where(
                (db.Fixture.status != "finished") | (db.Fixture.winner.is_distinct_from(db.PredictionResult.winner)))).all():
            log.warning("result of fixture %d was corrected by the feed, scoring it again", f.id)
            s.delete(r)
        s.flush()
        done = select(db.PredictionResult.fixture_id)
        rows = s.scalars(select(db.Fixture).where(db.Fixture.status == "finished", db.Fixture.winner.is_not(None), db.Fixture.id.not_in(done),
                                                  db.Fixture.id.in_(select(db.Prediction.fixture_id).distinct())))
        for f in rows:
            pred = s.scalar(select(db.Prediction).where(db.Prediction.fixture_id == f.id, db.Prediction.created_at < f.start_ts)
                            .order_by(db.Prediction.id.desc()).limit(1))
            if pred is None or pred.status != "ok":
                continue
            y = 1 - f.winner
            ll, br = losses([y], [pred.prob_a])
            s.add(db.PredictionResult(fixture_id=f.id, prediction_id=pred.id, settled_at=db.utcnow(), winner=f.winner,
                                      correct=(pred.prob_a >= 0.5) == (y == 1), log_loss=float(ll[0]), brier=float(br[0])))
            settled += 1
    return {"settled": settled}
