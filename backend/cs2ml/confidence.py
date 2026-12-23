"""Model confidence: how far the estimate could plausibly move, not how likely the favourite is to win.

A 52% match between two well documented teams is a high-confidence near-even call; an 80% favourite with six known
matches is a low-confidence one.
"""
from __future__ import annotations

import math

import numpy as np

MARGIN_SD = 0.27 * 400  # spread of a single match margin around expectation, in strength points
Z90 = 1.645


def evidence(a: dict, b: dict) -> dict:
    return {"sup_a": a["support"], "sup_b": b["support"], "long_a": a["support_long"], "long_b": b["support_long"],
            "lineups": a["has_lineup"] + b["has_lineup"], "new_faces": max(a["new_faces"], b["new_faces"]),
            "idle": max(a["inactive_days"], b["inactive_days"])}


def rating_noise(explainer, X) -> np.ndarray:
    """Standard error of the logit that comes from having seen each team only a limited number of times."""
    from .models import D_COLS
    out = np.zeros(len(X))
    for col, pair in (("d_shape", ("sup_a", "sup_b")), ("d_class", ("long_a", "long_b"))):
        i = D_COLS.index(col)
        slope = explainer.coef[i] / explainer.scale[i]
        var = sum(MARGIN_SD ** 2 / (np.asarray(X[c], float) + 1.0) for c in pair)
        out += slope ** 2 * var
    return np.sqrt(out)


def confidence(p: float, sd: float, ev: dict) -> dict:
    z = math.log(p / (1 - p))
    low, high = (1 / (1 + math.exp(-(z + s * Z90 * sd))) for s in (-1, 1))
    # Range width as it would be for an even match. Ranges shrink near 0% and 100% for purely arithmetic reasons, and
    # confidence must not reward lopsided matches for that.
    half = 1 / (1 + math.exp(-Z90 * sd)) - 0.5
    score = 1 / (1 + (half / 0.10) ** 2)
    notes = []
    if ev["lineups"] < 2:
        score *= 0.8 if ev["lineups"] == 1 else 0.65
        notes.append("No recent published lineup for " + ("one team" if ev["lineups"] == 1 else "either team"))
    if ev["new_faces"] >= 2:
        score *= 0.8
        notes.append("A lineup with two or more new players")
    if ev["idle"] > 30:
        score *= 0.85
        notes.append(f"One team has not played for {ev['idle']:.0f} days")
    if half > 0.12:
        notes.append("Few recent matches to judge from")
    level = "High" if score >= 0.58 else "Medium" if score >= 0.41 else "Low"
    return {"level": level, "score": round(score, 3), "low": low, "high": high, "notes": notes}
