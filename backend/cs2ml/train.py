"""Training: walk-forward validation, model selection against tuned Elo, one look at a held-out test window."""
from __future__ import annotations

import logging
import math
from datetime import timedelta

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import delete, func, select, update

from . import db, store
from .config import settings
from .evaluation import by_category, calibration, compare, losses, summary
from .features import EloParams, replay
from .confidence import confidence, evidence, rating_noise
from .models import CANDIDATES, D_COLS, ENSEMBLES, FEATURES, Explainer, Predictor, SymmetricLogit, expit

log = logging.getLogger(__name__)
TEST_DAYS = 60
FOLDS = 8
KEEP_ARTIFACTS = 10  # model files kept in the database; reports of all versions are kept forever
WARMUP = pd.Timestamp("2024-04-01", tz="UTC")  # ratings need a few months of results before they mean anything
FIRST_FOLD = pd.Timestamp("2025-04-01", tz="UTC")
GAP = pd.Timedelta(days=2)  # between training and evaluation rows, so that no match straddles the split
GROUPS = {
    "Opponent-adjusted strength": ["d_shape", "d_class", "d_elo", "d_elo_fast", "d_elo_slow", "d_margin_elo", "d_glicko", "d_opp_strength",
                                   "d_vs_top", "d_log_n", "d_rd", "d_win_rate"],
    "Recent form": ["d_beyond30", "d_beyond90"],
    "Map pool": ["d_map_series"],
    "Player performance": ["d_player_elo", "d_p_rating", "d_p_star", "d_p_weak", "d_p_form", "d_p_adr", "d_p_kast"],
    "Valve ranking": ["d_vrs_points", "d_vrs_rank"],
    "Current roster": ["d_roster", "d_together", "d_new_faces"],
    "Schedule and rest": ["d_inactive_days", "d_rest_days", "d_load7", "d_load30"],
    "Head-to-head": ["d_h2h"],
}
assert sorted(c for g in GROUPS.values() for c in g) == sorted(D_COLS)


def build_dataset(matches, rankings, params: EloParams | None = None) -> pd.DataFrame:
    rows = []

    def on_match(engine, m):
        a, b = engine.teams.get(m.key_a), engine.teams.get(m.key_b)
        if m.best_of is None or m.ts < WARMUP or not a or not b or min(a.n, b.n) < settings.min_team_matches:
            return
        f, v = engine.features(m.key_a, m.key_b, m.ts, m.best_of)
        rows.append(f | {"y": 1 - m.winner, "ts": m.ts, "uid": m.uid, "tier": m.tier, "lan": m.lan,
                         "names": (m.name_a, m.name_b), "event": m.event, **evidence(v["a"], v["b"])})

    replay(matches, rankings, params, on_match=on_match)
    d = pd.DataFrame(rows)
    d["ts"] = pd.to_datetime(d.ts, utc=True)
    d["day"] = d.ts.dt.date
    return d


def fit_temperature(z, y) -> float:
    """One symmetric calibration parameter: p = sigmoid(t * z)."""
    t = 1.0
    z, y = np.asarray(z, float), np.asarray(y, float)
    for _ in range(50):
        p = expit(t * z)
        t += ((y - p) * z).sum() / ((p * (1 - p) * z * z).sum() + 1e-9)
    return float(np.clip(t, 0.5, 1.5))


def walk_forward(dev: pd.DataFrame, edges, names=None) -> pd.DataFrame:
    parts = []
    for lo, hi in zip(edges, edges[1:]):
        train, val = dev[dev.ts < lo - GAP], dev[(dev.ts >= lo) & (dev.ts < hi)]
        parts.append(pd.DataFrame({k: make().fit(train, train.y).logits(val) for k, make in CANDIDATES.items()
                                   if names is None or k in names}, index=val.index).assign(fold=str(lo.date())))
        log.info("fold %s: %d train, %d validation", lo.date(), len(train), len(val))
    out = pd.concat(parts)
    for k, members in ENSEMBLES.items():
        if set(members) <= set(out.columns):
            out[k] = out[members].mean(axis=1)
    return out


def calibrated(oof: pd.DataFrame, name: str, y: pd.Series) -> pd.Series:
    """Calibration for each fold is learned from earlier folds only."""
    parts, folds = [], sorted(oof.fold.unique())
    for i, f in enumerate(folds):
        now, before = oof[oof.fold == f], oof[oof.fold < f]
        t = fit_temperature(before[name], y[before.index]) if i else 1.0
        parts.append(pd.Series(expit(t * now[name]), now.index))
    return pd.concat(parts)


def slices(d: pd.DataFrame, p: np.ndarray) -> dict:
    tier = d.tier.map({1: "S-tier", 2: "A-tier", 3: "B-tier"}).fillna("Lower or not listed")
    lan = d.lan.map({True: "LAN", False: "Online"}).fillna("Unknown")
    out = {}
    for name, col in (("tier", tier), ("format", "BO" + d.s_best_of.astype(int).astype(str)), ("venue", lan)):
        out[name] = [{"group": g, **summary(d.y[m], p[m])} for g in sorted(col.unique()) if (m := (col == g).to_numpy()).sum() >= 30]
    return out


def fit_members(name: str, d: pd.DataFrame) -> dict:
    return {m: CANDIDATES[m]().fit(d, d.y) for m in ENSEMBLES.get(name, [name])}


def train() -> dict:
    with db.session_scope() as s:
        matches, rankings = store.load_history(s)
    d = build_dataset(matches, rankings)
    end = d.ts.max()
    test_start = (end - pd.Timedelta(days=TEST_DAYS)).normalize()
    dev, test = d[d.ts < test_start], d[d.ts >= test_start]
    if len(dev) < 5000 or len(test) < 200:
        raise RuntimeError(f"not enough history to train honestly: {len(dev)} development and {len(test)} test matches")
    edges = list(pd.date_range(FIRST_FOLD, test_start, periods=FOLDS + 1))
    oof = walk_forward(dev, edges)
    val = dev.loc[oof.index]
    base = calibrated(oof, "elo_baseline", val.y).loc[val.index].to_numpy()
    table = []
    for name in [*CANDIDATES, *ENSEMBLES]:
        p = calibrated(oof, name, val.y).loc[val.index].to_numpy()
        table.append({"model": name, "validation": summary(val.y, p), "vs_elo": compare(val.y, p, base, val.day)})

    # Selection uses validation only: best log loss among models whose gain over Elo is clearly above noise.
    better = [r for r in table if r["vs_elo"]["high"] < 0]
    chosen = min(better, key=lambda r: r["validation"]["log_loss"])["model"] if better else "elo_baseline"
    temperature = fit_temperature(oof[chosen], val.y)
    log.info("selected %s (temperature %.3f)", chosen, temperature)

    # The test window is scored once, with models that never saw it. It does not influence the choice above.
    train_rows = dev[dev.ts < test_start - GAP]
    fitted = {k: make().fit(train_rows, train_rows.y).logits(test) for k, make in CANDIDATES.items()}
    fitted |= {k: np.mean([fitted[m] for m in ms], axis=0) for k, ms in ENSEMBLES.items()}
    base_t = expit(fit_temperature(oof["elo_baseline"], val.y) * fitted["elo_baseline"])
    for r in table:
        p = expit(fit_temperature(oof[r["model"]], val.y) * fitted[r["model"]])
        r["test"], r["test_vs_elo"] = summary(test.y, p), compare(test.y, p, base_t, test.day)
    p_test = expit(temperature * fitted[chosen])
    p_val = calibrated(oof, chosen, val.y).loc[val.index].to_numpy()

    # Which feature groups carry the signal? Measured on validation with the fast linear model.
    ablation = []
    full = _oof_logit(dev, edges, [])
    for group, cols in GROUPS.items():
        z = _oof_logit(dev, edges, cols)
        ablation.append({"group": group, "log_loss_increase": float(losses(val.y, expit(z.loc[val.index]))[0].mean()
                                                                  - losses(val.y, expit(full.loc[val.index]))[0].mean())})

    members = fit_members(chosen, d)
    explainer = Explainer().fit(d, d.y)
    rng = np.random.default_rng(11)
    days = d.day.unique()
    boots = []
    for _ in range(16):  # how much would the answer move with a different sample of history?
        w = pd.Series(np.bincount(rng.integers(0, len(days), len(days)), minlength=len(days)), days)
        boots.append(SymmetricLogit().fit(d, d.y, d.day.map(w).to_numpy(float)))
    created = db.utcnow()
    version = f"{created:%Y%m%d-%H%M%S}-{chosen}"
    boot_sd = float(np.std([b.logits(d) for b in boots], axis=0).mean())
    conf = _confidence_table(pd.concat([
        val.assign(p=p_val, spread=_spread(oof.loc[val.index])), test.assign(p=p_test, spread=_spread(pd.DataFrame(fitted, index=test.index)))]),
        explainer, boot_sd)
    recent = test.assign(p=p_test).sort_values("ts").tail(400)
    shown = [{"start": r.ts.isoformat(), "team_a": r.names[0], "team_b": r.names[1], "event": r.event, "best_of": int(r.s_best_of),
              "prob_a": round(float(r.p), 4), "winner": int(1 - r.y)} for r in recent.itertuples()]
    report = {
        "chosen": chosen, "temperature": temperature, "rows": {"development": len(dev), "test": len(test), "final_fit": len(d)},
        "windows": {"train_from": str(d.ts.min()), "validation_from": str(edges[0]), "test_from": str(test_start), "test_to": str(end)},
        "candidates": table, "test_slices": slices(test, p_test), "test_calibration": calibration(test.y, p_test),
        "validation_calibration": calibration(val.y, p_val), "test_categories": by_category(test.y, p_test),
        "validation_categories": by_category(val.y, p_val), "ablation": sorted(ablation, key=lambda r: -r["log_loss_increase"]),
        "confidence_levels": conf, "history_matches": len(matches), "test_predictions": shown, "features": FEATURES}
    settings.model_dir.mkdir(parents=True, exist_ok=True)
    path = settings.model_dir / f"{version}.joblib"
    joblib.dump({"predictor": Predictor(chosen, members, temperature, explainer, {"version": version, "features": FEATURES}),
                 "boots": boots, "elo_params": EloParams()}, path, compress=3)
    # Last safety check on data no candidate was fitted to: never replace a working model with one that is worse than
    # guessing or clearly worse than plain Elo.
    result = next(r for r in table if r["model"] == chosen)
    sound = result["test"]["log_loss"] < math.log(2) and result["test_vs_elo"]["low"] <= 0
    with db.session_scope() as s:
        current = s.scalar(select(db.ModelVersion.report).where(db.ModelVersion.is_active))
        activate = sound or current is None or current.get("features") != FEATURES  # a model for other inputs cannot be used
        if activate:
            s.execute(update(db.ModelVersion).values(is_active=False))
        s.add(db.ModelVersion(version=version, created_at=created, algorithm=chosen, is_active=activate, train_start=d.ts.min().to_pydatetime(),
                              train_end=end.to_pydatetime(), n_train=len(d), report=report, artifact=path.name))
        s.flush()
        s.add(db.ModelArtifact(version=version, data=path.read_bytes()))
        s.flush()
        keep = select(db.ModelVersion.version).order_by(db.ModelVersion.created_at.desc()).limit(KEEP_ARTIFACTS)
        s.execute(delete(db.ModelArtifact).where(db.ModelArtifact.version.not_in(list(s.scalars(keep))),
                                                 db.ModelArtifact.version.not_in(select(db.ModelVersion.version).where(db.ModelVersion.is_active))))
    return {"version": version, "chosen": chosen, "activated": activate, "test": result["test"]}


def _oof_logit(dev, edges, dropped) -> pd.Series:
    x = dev.copy()
    x[dropped] = 0.0
    parts = []
    for lo, hi in zip(edges, edges[1:]):
        a, b = x[x.ts < lo - GAP], x[(x.ts >= lo) & (x.ts < hi)]
        parts.append(pd.Series(SymmetricLogit().fit(a, a.y).logits(b), b.index))
    return pd.concat(parts)


def _spread(z: pd.DataFrame) -> pd.Series:
    """Disagreement between independent model families, as a standard deviation in logits."""
    return z[["logistic_regression", "xgboost", "lightgbm", "catboost"]].std(axis=1)


def _confidence_table(t: pd.DataFrame, explainer: Explainer, boot_sd: float) -> list[dict]:
    noise = rating_noise(explainer, t)
    got = [confidence(p, float(np.sqrt(n * n + s * s + boot_sd ** 2)), e) for p, n, s, e in
           zip(t.p, noise, t.spread, t[["lineups", "new_faces", "idle"]].to_dict("records"))]
    level, width = np.array([g["level"] for g in got]), np.array([g["high"] - g["low"] for g in got])
    return [{"level": lv, "mean_range": float(width[level == lv].mean()), **summary(t.y[level == lv], t.p[level == lv])}
            for lv in ("High", "Medium", "Low") if (level == lv).any()]


def due() -> bool:
    """Is the periodic retraining due? (A missing or unreadable model is handled by the job runner.)"""
    with db.session_scope() as s:
        newest = s.scalar(select(func.max(db.ModelVersion.created_at)))
        failed = s.scalar(select(func.max(db.JobRun.started_at)).where(db.JobRun.job == "train", db.JobRun.status == "error"))
        if failed and db.utcnow() - failed < timedelta(hours=12):
            return False  # the current model keeps working; do not retry a failing training run every cycle
        return newest is None or db.utcnow() - newest > timedelta(days=settings.retrain_days)
