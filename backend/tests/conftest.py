"""Shared helpers. Set CS2_TEST_DATABASE_URL to run the database tests on PostgreSQL; its tables are dropped first."""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import joblib
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cs2ml import db, train  # noqa: E402
from cs2ml.config import settings  # noqa: E402
from cs2ml.features import EloParams  # noqa: E402
from cs2ml.merge import Merged  # noqa: E402
from cs2ml.models import FEATURES, Explainer, Predictor, SymmetricLogit  # noqa: E402
from cs2ml.records import MapResult  # noqa: E402

NOW = datetime.now(timezone.utc).replace(microsecond=0)
TEAMS = [f"squad{i:02d}" for i in range(12)]
MAPS = ["Mirage", "Inferno", "Nuke", "Ancient", "Dust2"]


def league(n=900, days=300, end=NOW, seed=3) -> list[Merged]:
    """A synthetic league with known strengths: squad00 is the weakest team, squad11 the strongest."""
    rng = np.random.default_rng(seed)
    strength = np.linspace(-1.2, 1.2, len(TEAMS))
    out = []
    for i in range(n):
        a, b = sorted(rng.choice(len(TEAMS), 2, replace=False))
        ts = end - timedelta(days=days) + timedelta(days=days * i / n) - timedelta(hours=6)
        p = 1 / (1 + np.exp(-(strength[a] - strength[b])))
        maps, wins = [], [0, 0]
        while max(wins) < 2:
            w = int(rng.random() > p)
            lose = int(rng.integers(2, 12))
            maps.append(MapResult(len(maps) + 1, str(rng.choice(MAPS)), *((13, lose) if w == 0 else (lose, 13)), w))
            wins[w] += 1
        out.append(Merged(TEAMS[a], TEAMS[b], TEAMS[a].title(), TEAMS[b].title(), ts, True, int(wins[1] > wins[0]), 3, *wins,
                          event="Test League", tier=2, roster_a=[f"p{a}_{k}" for k in range(5)], roster_b=[f"p{b}_{k}" for k in range(5)],
                          maps=maps, ids={"kaggle_history": str(i)}))
    return out


@pytest.fixture(scope="session")
def history():
    return league()


@pytest.fixture(scope="session")
def dataset(history):
    return train.build_dataset(history, [])


@pytest.fixture(scope="session")
def bundle(dataset):
    y = dataset.y
    predictor = Predictor("logistic_regression", {"logistic_regression": SymmetricLogit().fit(dataset, y)}, 1.0, Explainer().fit(dataset, y), {"features": FEATURES})
    return {"predictor": predictor, "boots": [SymmetricLogit(ridge=r).fit(dataset, y) for r in (30.0, 50.0, 80.0)], "elo_params": EloParams()}


@pytest.fixture
def database(tmp_path, monkeypatch):
    url = os.getenv("CS2_TEST_DATABASE_URL", "")
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "database_url", url)
    monkeypatch.setattr(db, "_engine", None)
    if url:
        db.Base.metadata.drop_all(db.make_engine())
    yield db.get_engine()
    db._engine.dispose()


@pytest.fixture
def ready(database, history, bundle):
    """A database with history and an active model, but no fixtures yet."""
    from cs2ml import store
    settings.model_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, settings.model_dir / "test.joblib")
    with db.session_scope() as s:
        store.ensure_sources(s)
        store.sync_history(s, history, [])
        s.add(db.ModelVersion(version="test", created_at=NOW, algorithm="logistic_regression", is_active=True, train_start=NOW, train_end=NOW,
                              n_train=900, artifact="test.joblib", report={"chosen": "logistic_regression", "candidates": [
                                  {"model": "logistic_regression", "test": {"n": 0}}], "test_predictions": []}))
    return database
