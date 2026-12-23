"""Metrics, all orientation-neutral: every match counts from both teams' point of view."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

BINS = [0.5, 0.55, 0.65, 0.75, 1.0001]
LABELS = ["Near Even", "Moderate Favorite", "Strong Favorite", "Very Strong Favorite"]


def category(p: float) -> str:
    # Rounded first, so the label always agrees with the one-decimal percentage on screen.
    p = round(max(p, 1 - p), 3)
    return LABELS[int(np.searchsorted(BINS, p, side="right")) - 1]


def losses(y, p):
    y, p = np.asarray(y, float), np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p)), (p - y) ** 2


def summary(y, p) -> dict:
    y, p = np.asarray(y, float), np.asarray(p, float)
    if len(y) == 0:
        return {"n": 0}
    ll, br = losses(y, p)
    fav = np.maximum(p, 1 - p)
    hit = np.where(p == 0.5, 0.5, (p > 0.5) == (y == 1)).astype(float)
    ece = 0.0
    for lo in np.arange(0.5, 1.0, 0.05):
        m = (fav >= lo) & (fav < lo + 0.05 + (1e-9 if lo > 0.94 else 0))
        if m.any():
            ece += m.mean() * abs(hit[m].mean() - fav[m].mean())
    return {"n": int(len(y)), "accuracy": float(hit.mean()), "log_loss": float(ll.mean()), "brier": float(br.mean()),
            "auc": float(roc_auc_score(np.concatenate([y, 1 - y]), np.concatenate([p, 1 - p]))) if len(y) > 1 else None,
            "ece": float(ece), "mean_confidence": float(fav.mean())}


def calibration(y, p, edges=(0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 1.0001)) -> list[dict]:
    y, p = np.asarray(y, float), np.asarray(p, float)
    fav, hit = np.maximum(p, 1 - p), np.where(p >= 0.5, y, 1 - y)
    out = []
    for lo, hi in zip(edges, edges[1:]):
        m = (fav >= lo) & (fav < hi)
        n = int(m.sum())
        if n:
            rate = hit[m].mean()
            out.append({"low": lo, "high": min(hi, 1.0), "n": n, "predicted": float(fav[m].mean()), "actual": float(rate),
                        "se": float(np.sqrt(max(rate * (1 - rate), 0.01) / n))})
    return out


def by_category(y, p) -> list[dict]:
    y, p = np.asarray(y, float), np.asarray(p, float)
    cats = np.array([category(x) for x in p])
    return [{"category": c, **summary(y[cats == c], p[cats == c])} for c in reversed(LABELS)]


def compare(y, p_new, p_base, days, rounds=2000, seed=1) -> dict:
    """Log-loss gain over the baseline. Whole days are resampled, because matches on one day are not independent."""
    diff = losses(y, p_new)[0] - losses(y, p_base)[0]
    g = pd.DataFrame({"d": diff, "day": np.asarray(days)}).groupby("day").d.agg(["sum", "count"]).to_numpy()
    idx = np.random.default_rng(seed).integers(0, len(g), (rounds, len(g)))
    boots = g[idx, 0].sum(1) / g[idx, 1].sum(1)
    return {"delta": float(diff.mean()), "low": float(np.quantile(boots, 0.025)), "high": float(np.quantile(boots, 0.975))}
