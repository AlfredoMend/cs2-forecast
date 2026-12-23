"""The properties a match model must have: no knowledge of the future, no side bias, honest confidence."""
import copy
from datetime import timedelta

import numpy as np
import pytest

from cs2ml.confidence import confidence
from cs2ml.evaluation import category, compare, summary
from cs2ml.features import replay
from cs2ml.models import FEATURES, expit, flip
from cs2ml.train import GAP, build_dataset

EV = {"lineups": 2, "new_faces": 0, "idle": 1}


def test_future_results_never_change_past_features(history, dataset):
    cut = history[600].ts
    changed = copy.deepcopy(history)
    for m in changed:
        if m.ts >= cut:  # rewrite everything from the cut on
            m.winner, m.score_a, m.score_b, m.roster_a = 1 - m.winner, m.score_b, m.score_a, ["x1", "x2", "x3", "x4", "x5"]
            m.maps = [x.flipped() for x in m.maps]
    other = build_dataset(changed, [])
    a, b = dataset[dataset.ts <= cut], other[other.ts <= cut]
    assert len(a) == len(b) > 300
    np.testing.assert_allclose(a[FEATURES].to_numpy(float), b[FEATURES].to_numpy(float), equal_nan=True)


def test_a_result_is_invisible_until_it_is_available(history):
    last = history[-1]
    before = replay(history, [], until=last.available_ts - timedelta(seconds=1))
    after = replay(history, [], until=last.available_ts + timedelta(seconds=1))
    assert after.teams[last.key_a].n == before.teams[last.key_a].n + 1


def test_swapping_the_teams_mirrors_the_probability(history, bundle):
    import pandas as pd
    engine = replay(history, [])
    when = history[-1].ts + timedelta(days=1)
    for a, b in (("squad02", "squad09"), ("squad05", "squad06"), ("squad11", "squad00")):
        p, q = (float(expit(bundle["predictor"].member_logits(pd.DataFrame([engine.features(x, y, when, 3)[0]]))[0].mean())) for x, y in ((a, b), (b, a)))
        assert p + q == pytest.approx(1.0, abs=1e-9)


def test_model_learns_the_real_order_and_beats_guessing(history, dataset, bundle):
    import pandas as pd
    engine = replay(history, [])
    when = history[-1].ts + timedelta(days=1)
    strong = float(expit(bundle["predictor"].member_logits(pd.DataFrame([engine.features("squad11", "squad00", when, 3)[0]]))[0].mean()))
    assert strong > 0.8
    split = dataset.ts.quantile(0.7)
    from cs2ml.models import SymmetricLogit
    fit, test = dataset[dataset.ts < split - GAP], dataset[dataset.ts >= split]
    got = summary(test.y, expit(SymmetricLogit().fit(fit, fit.y).logits(test)))
    assert got["log_loss"] < 0.66 and got["accuracy"] > 0.6


def test_flip_is_its_own_inverse(dataset):
    x = dataset[FEATURES].head(50)
    np.testing.assert_allclose(flip(flip(x)).to_numpy(float), x.to_numpy(float), equal_nan=True)


@pytest.mark.parametrize("p,label", [(0.5, "Near Even"), (0.5494, "Near Even"), (0.55, "Moderate Favorite"), (0.4, "Moderate Favorite"),
                                     (0.65, "Strong Favorite"), (0.7494, "Strong Favorite"), (0.75, "Very Strong Favorite"), (0.02, "Very Strong Favorite")])
def test_categories(p, label):
    assert category(p) == label


def test_confidence_is_about_evidence_not_the_favourite():
    assert confidence(0.52, 0.15, EV)["score"] == confidence(0.85, 0.15, EV)["score"]
    assert confidence(0.6, 0.15, EV)["score"] > confidence(0.6, 0.5, EV)["score"]
    assert confidence(0.6, 0.15, EV)["score"] > confidence(0.6, 0.15, EV | {"lineups": 0})["score"]
    c = confidence(0.6, 0.3, EV)
    assert 0 < c["low"] < 0.6 < c["high"] < 1


def test_metrics_do_not_depend_on_who_is_listed_first():
    rng = np.random.default_rng(0)
    p = rng.uniform(0.1, 0.9, 400)
    y = (rng.random(400) < p).astype(float)
    a, b = summary(y, p), summary(1 - y, 1 - p)
    assert all(a[k] == pytest.approx(b[k]) for k in a)
    same = compare(y, p, p, np.arange(400) // 10)
    assert same["delta"] == same["low"] == same["high"] == 0


def test_form_counts_only_the_last_30_and_90_days(history):
    ts = history[-1].ts + timedelta(days=1)
    engine = replay(history, [])
    v = engine.view("squad05", ts.timestamp())
    for days in (30, 90):
        won = [(m.key_a if m.winner == 0 else m.key_b) == "squad05" for m in history if "squad05" in (m.key_a, m.key_b) and ts - m.ts <= timedelta(days=days)]
        recs = [r for r in engine.teams["squad05"].recs if ts.timestamp() - r.ts <= days * 86400]
        assert len(recs) == len(won) > 3
        assert v[f"beyond{days}"] == pytest.approx((sum(won) - sum(r.exp for r in recs)) / (len(won) + 5))


def test_the_players_matter_and_not_only_the_team_name(history, bundle):
    import pandas as pd
    engine, when = replay(history, []), history[-1].ts + timedelta(days=1)
    strong = [f"p11_{k}" for k in range(5)]

    def chance(roster):
        f, v = engine.features("squad00", "squad05", when, 3, roster, None)
        return float(expit(bundle["predictor"].member_logits(pd.DataFrame([f]))[0].mean())), v["a"]["roster"]
    (p_own, r_own), (p_new, r_new) = chance(None), chance(strong)
    assert r_new > r_own + 50 and p_new > p_own


def test_a_result_published_late_is_filed_under_its_own_date(history):
    late = copy.deepcopy(history[-40])
    late.ids = {"valve_vrs": f"{history[-5].ts:%Y_%m_%d}:1"}
    engine = replay([*history[:-40], late, *history[-39:]], [])
    recs = engine.teams[late.key_a].recs
    assert late.uid in [r.uid for r in recs] and [r.ts for r in recs] == sorted(r.ts for r in recs)
