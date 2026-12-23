"""Candidate models. All of them are exactly symmetric: swapping the teams turns p into 1 - p."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier

from .features import DIFFS

D_COLS = [f"d_{k}" for k in DIFFS] + ["d_log_n", "d_vrs_rank", "d_map_series", "d_h2h"]
S_COLS = ["s_best_of", "s_strength", "s_min_n", "s_rd", "s_h2h_n", "s_support"]
FEATURES = D_COLS + S_COLS
THREADS = 6


def expit(z):
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def flip(X: pd.DataFrame) -> pd.DataFrame:
    out = X.copy()
    out[D_COLS] = -out[D_COLS]
    return out


CORE = ("d_shape", "d_class", "d_elo", "d_glicko", "d_margin_elo", "d_player_elo", "d_map_series")  # may weigh differently by format and experience


class EloBaseline:
    """The bar to beat: rating difference only, with one slope per match format."""

    def fit(self, X, y, w=None):
        self.slopes = {}
        for name, mask in self._groups(X):
            x, t = X.d_elo.to_numpy()[mask] / 400, np.asarray(y)[mask]
            s = 1.5
            for _ in range(25):
                p = expit(s * x)
                s += (((t - p) * x).sum() - 0.5 * (s - 1.5)) / ((p * (1 - p) * x * x).sum() + 0.5)
            self.slopes[name] = float(s)
        return self

    @staticmethod
    def _groups(X):
        bo = X.s_best_of.to_numpy()
        return [("bo1", bo == 1), ("bo3+", bo != 1)]

    def logits(self, X):
        out = np.zeros(len(X))
        for name, mask in self._groups(X):
            out[mask] = self.slopes[name] * X.d_elo.to_numpy()[mask] / 400
        return out


class SymmetricLogit:
    """Logistic regression on team differences without intercept, plus format and experience interactions."""

    def __init__(self, ridge=50.0):
        self.ridge = ridge

    def _design(self, X):
        Z = X[D_COLS].to_numpy(float) / self.scale
        Z = np.nan_to_num(Z, nan=0.0)
        bo1 = (X.s_best_of.to_numpy() == 1).astype(float)[:, None]
        bo5 = (X.s_best_of.to_numpy() == 5).astype(float)[:, None]
        few = np.exp(-np.expm1(X.s_min_n.to_numpy()) / 25)[:, None]
        core = Z[:, self.core]
        return np.clip(np.hstack([Z, core * bo1, core * bo5, core * few]), -6, 6)

    def fit(self, X, y, w=None):
        self.scale = np.sqrt(np.nanmean(X[D_COLS].to_numpy(float) ** 2, axis=0)) + 1e-9
        self.core = [D_COLS.index(c) for c in CORE]
        Z, y = self._design(X), np.asarray(y, float)
        w = np.ones(len(y)) if w is None else np.asarray(w, float)
        beta = np.zeros(Z.shape[1])
        for _ in range(50):  # Newton steps on the ridge-penalised likelihood
            p = expit(Z @ beta)
            grad = Z.T @ (w * (y - p)) - self.ridge * beta
            hess = (Z * (w * p * (1 - p))[:, None]).T @ Z + self.ridge * np.eye(Z.shape[1])
            step = np.linalg.solve(hess, grad)
            beta += step
            if np.abs(step).max() < 1e-7:
                break
        self.coef = beta
        return self

    def logits(self, X):
        return self._design(X) @ self.coef


NEGATIVE = {"d_rd", "d_inactive_days", "d_new_faces", "d_load7", "d_load30"}  # more of these is not better
UNSIGNED = {"d_rest_days"}


class Explainer:
    """Logistic model whose weights may only point the sensible way, so every reason it gives reads correctly.

    Used for explanations, not for the probability. Its agreement with the deployed model is measured in training.
    """

    def fit(self, X, y, w=None, ridge=20.0):
        from scipy.optimize import minimize
        A = X[D_COLS].to_numpy(float)
        self.scale = np.sqrt(np.nanmean(A ** 2, axis=0)) + 1e-9
        Z, y = self._z(X), np.asarray(y, float)

        def loss(b):
            z = Z @ b
            return np.logaddexp(0, z).sum() - y @ z + ridge / 2 * b @ b, Z.T @ (expit(z) - y) + ridge * b

        bounds = [(None, None) if c in UNSIGNED else ((None, 0) if c in NEGATIVE else (0, None)) for c in D_COLS]
        self.coef = minimize(loss, np.zeros(len(D_COLS)), jac=True, bounds=bounds, method="L-BFGS-B").x
        return self

    def _z(self, X):
        return np.clip(np.nan_to_num(X[D_COLS].to_numpy(float) / self.scale, nan=0.0), -6, 6)

    def logits(self, X):
        return self._z(X) @ self.coef

    def contributions(self, X):
        return self._z(X) * self.coef


class SymmetricTrees:
    """Any tree model: trained on both orientations, and averaged over both when predicting."""

    def __init__(self, make, fill=False):
        self.make, self.fill = make, fill

    def _x(self, X):
        X = X[FEATURES].astype(np.float32)
        return X.fillna(0.0) if self.fill else X

    def fit(self, X, y, w=None):
        y = np.asarray(y)
        both = pd.concat([X[FEATURES], flip(X[FEATURES])], ignore_index=True)
        weights = None if w is None else np.concatenate([w, w])
        self.model = self.make().fit(self._x(both), np.concatenate([y, 1 - y]), sample_weight=weights)
        return self

    def logits(self, X):
        X = X[FEATURES]
        return (logit(self.model.predict_proba(self._x(X))[:, 1]) - logit(self.model.predict_proba(self._x(flip(X)))[:, 1])) / 2


def _xgb():
    from xgboost import XGBClassifier
    return XGBClassifier(n_estimators=350, max_depth=3, learning_rate=0.03, subsample=0.7, colsample_bytree=0.5, min_child_weight=60,
                         reg_lambda=20, tree_method="hist", n_jobs=THREADS, random_state=7, eval_metric="logloss")


def _lgbm():
    from lightgbm import LGBMClassifier
    return LGBMClassifier(n_estimators=350, num_leaves=8, learning_rate=0.03, subsample=0.7, subsample_freq=1, colsample_bytree=0.5,
                          min_child_samples=150, reg_lambda=20, n_jobs=THREADS, random_state=7, verbose=-1)


def _cat():
    from catboost import CatBoostClassifier
    return CatBoostClassifier(iterations=450, depth=4, learning_rate=0.04, l2_leaf_reg=30, rsm=0.5, thread_count=THREADS,
                              random_seed=7, verbose=0, allow_writing_files=False)


def _rf():
    return RandomForestClassifier(n_estimators=160, min_samples_leaf=30, max_features=0.25, max_samples=0.4, n_jobs=THREADS, random_state=7)


class SingleFeature:
    """A rating system on its own, with a fitted slope per format."""

    def __init__(self, col):
        self.col = col

    def fit(self, X, y, w=None):
        self.base = EloBaseline().fit(X.assign(d_elo=X[self.col]), y)
        return self

    def logits(self, X):
        return self.base.logits(X.assign(d_elo=X[self.col]))


CANDIDATES = {
    "elo_baseline": EloBaseline,
    "glicko": lambda: SingleFeature("d_glicko"),
    "player_elo": lambda: SingleFeature("d_player_elo"),
    "logistic_regression": SymmetricLogit,
    "random_forest": lambda: SymmetricTrees(_rf, fill=True),
    "xgboost": lambda: SymmetricTrees(_xgb),
    "lightgbm": lambda: SymmetricTrees(_lgbm),
    "catboost": lambda: SymmetricTrees(_cat),
}
# Equal weights on purpose: fitted weights would need their own held-out data and rarely beat a plain average.
ENSEMBLES = {
    "ensemble_boosting": ["xgboost", "lightgbm", "catboost"],
    "ensemble_all": ["logistic_regression", "xgboost", "lightgbm", "catboost"],
}


class Predictor:
    """What gets deployed: member models, averaged in logit space, with a calibration temperature."""

    def __init__(self, name: str, members: dict, temperature: float, explainer: Explainer, meta: dict):
        self.name, self.members, self.temperature, self.explainer, self.meta = name, members, temperature, explainer, meta

    def member_logits(self, X) -> np.ndarray:
        return np.column_stack([m.logits(X) for m in self.members.values()])

    def predict(self, X) -> np.ndarray:
        return expit(self.member_logits(X).mean(axis=1) * self.temperature)
