"""The live path on a real database: slate, snapshots, results, scoring, payloads."""
import json
from datetime import timedelta

import joblib
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from conftest import NOW, league
from cs2ml import api, db, export, jobs, predict, store, train
from cs2ml.config import settings
from cs2ml.merge import Aliases
from cs2ml.sources.polymarket import FeedMatch


def feed(uid="ps:1", a="Squad11", b="Squad00", hours=5.0, **kw):
    return FeedMatch(uid, "polymarket", a, b, NOW + timedelta(hours=hours), kw.pop("best_of", 3), kw.pop("status", "scheduled"), event=kw.pop("event", "Test League"), **kw)


def put(*rows):
    with db.session_scope() as s:
        return store.upsert_fixtures(s, list(rows), Aliases())


def snapshots():
    with db.session_scope() as s:
        return list(s.scalars(select(db.Prediction).order_by(db.Prediction.id)))


def shift(uid, **values):
    with db.session_scope() as s:
        s.execute(update(db.Fixture).where(db.Fixture.uid == uid).values(**values))


def test_snapshots_are_stored_once_and_only_when_something_changed(ready):
    put(feed(), feed("ps:2", b="Nobody Knows Us"), feed("ps:3", event="Streamers Battle"), feed("ps:4", best_of=None))
    assert predict.run_predictions() == {"upcoming": 4, "stored": 4, "unavailable": 3}
    ok, unknown, show, no_format = snapshots()
    assert ok.prob_a > 0.7 and ok.prob_a + ok.prob_b == pytest.approx(1) and ok.prob_a_low < ok.prob_a < ok.prob_a_high
    assert "Only 0 rated matches" in unknown.reason and unknown.prob_a is None
    assert "Show match" in show.reason and "format" in no_format.reason
    assert predict.run_predictions()["stored"] == 0
    put(feed("ps:4", best_of=3))
    assert predict.run_predictions()["stored"] == 1 and snapshots()[-1].trigger == "Enough data now"


def test_started_matches_get_no_prediction(ready):
    put(feed(hours=-0.1), feed("ps:2", status="live"), feed("ps:3", hours=settings.lookahead_hours + 5))
    assert predict.run_predictions()["stored"] == 0


def test_predictions_cannot_be_rewritten(ready):
    put(feed())
    predict.run_predictions()
    for sql in ("UPDATE predictions SET prob_a = 0.99", "DELETE FROM predictions"):
        with pytest.raises(DBAPIError, match="append-only"):
            with db.session_scope() as s:
                s.execute(text(sql))
    assert len(snapshots()) == 1


def test_scoring_uses_the_last_snapshot_before_the_start(ready):
    put(feed(), feed("ps:2", a="Squad03", b="Squad04"))
    predict.run_predictions()
    first = snapshots()[0]
    with db.session_scope() as s:  # a copy stamped after the start must never be scored
        late = {c.name: getattr(first, c.name) for c in db.Prediction.__table__.columns if c.name != "id"}
        s.add(db.Prediction(**late | {"created_at": first.fixture_start_ts + timedelta(minutes=5), "prob_a": 0.01, "prob_b": 0.99}))
    assert predict.settle()["settled"] == 0
    put(feed(status="finished", winner=0, score_a=2, score_b=0), feed("ps:2", a="Squad03", b="Squad04", status="cancelled"))
    assert predict.settle()["settled"] == 1 and predict.settle()["settled"] == 0
    with db.session_scope() as s:
        (r,) = s.scalars(select(db.PredictionResult))
    assert r.prediction_id == first.id and r.correct and r.log_loss < 0.5
    shift("ps:1", winner=1)  # the feed corrects itself
    assert predict.settle()["settled"] == 1
    with db.session_scope() as s:
        (r,) = s.scalars(select(db.PredictionResult))
    assert not r.correct


def test_finished_matches_never_reopen_and_lost_ones_expire(ready):
    put(feed(status="finished", winner=0, score_a=2, score_b=1), feed("ps:2", hours=-20), feed("ps:3", hours=-24 * 5))
    put(feed(status="live"))
    with db.session_scope() as s:
        assert store.expire_fixtures(s) == 2
        assert [f.status for f in s.scalars(select(db.Fixture).order_by(db.Fixture.uid))] == ["finished", "postponed", "unknown"]


def test_rescheduling_is_recorded(ready):
    put(feed())
    predict.run_predictions()
    assert put(feed(hours=30))["rescheduled"] == 1
    predict.run_predictions()
    assert snapshots()[-1].trigger == "Match rescheduled"


def test_history_sync_is_idempotent_and_refuses_to_shrink(ready, history):
    with db.session_scope() as s:
        assert store.sync_history(s, history, [])["written"] == 0
        with pytest.raises(RuntimeError, match="refusing to shrink"):
            store.sync_history(s, history[:100], [])
    with db.session_scope() as s:
        loaded, _ = store.load_history(s)
    assert [(m.uid, m.winner, len(m.maps)) for m in loaded] == [(m.uid, m.winner, len(m.maps)) for m in sorted(history, key=lambda m: (m.ts, m.uid))]


def test_model_file_is_restored_from_the_database(ready):
    path = settings.model_dir / "test.joblib"
    with db.session_scope() as s:
        s.add(db.ModelArtifact(version="test", data=path.read_bytes()))
    path.unlink()
    assert predict.model_ready() and not train.due()
    put(feed())
    assert predict.run_predictions()["stored"] == 1 and path.exists()
    path.write_bytes(b"not a model")
    assert not predict.model_ready()  # triggers training instead of failing every cycle
    path.unlink()
    with db.session_scope() as s:
        s.execute(text("DELETE FROM model_artifacts"))
    assert not predict.model_ready()


def test_retraining_schedule(ready):
    def move(days):
        with db.session_scope() as s:
            s.execute(update(db.ModelVersion).values(created_at=db.utcnow() - timedelta(days=days)))
    assert not train.due()
    move(settings.retrain_days + 1)
    assert train.due()
    with db.session_scope() as s:
        s.add(db.JobRun(job="train", started_at=db.utcnow(), status="error"))
    assert not train.due()  # a failed attempt is not repeated every cycle while the old model still works


def test_one_failing_step_does_not_stop_the_others(ready, monkeypatch):
    def broken(*_, **__):
        raise RuntimeError("feed down")
    put(feed())
    monkeypatch.setattr(jobs, "RETRY_WAIT", 0)
    monkeypatch.setattr(jobs.ingest, "refresh_fixtures", broken)
    monkeypatch.setattr(jobs.ingest, "refresh_history", broken)
    out = jobs.cycle()
    assert out["fixtures"] is None and out["history"] is None and out["predict"]["stored"] == 1
    with db.session_scope() as s:
        assert [r.status for r in s.scalars(select(db.JobRun).where(db.JobRun.job == "fixtures"))] == ["error", "error"]


@pytest.fixture
def client(ready, monkeypatch):
    put(feed(), feed("ps:2", a="Squad03", b="Squad04", hours=6), feed("ps:3", b="Nobody"))
    jobs.run("predict", predict.run_predictions)
    put(feed("ps:2", a="Squad03", b="Squad04", hours=6, status="finished", winner=1, score_a=0, score_b=2))
    predict.settle()
    api._cache.clear()
    with TestClient(api.app) as c:
        yield c


def test_api(client, monkeypatch, tmp_path):
    get = lambda p: client.get(f"/api/v1/{p}")  # noqa: E731
    slate = get("slate").json()
    assert [m["team_b"]["name"] for m in slate["matches"]] == ["Squad00", "Nobody"]
    p = slate["matches"][0]["prediction"]
    assert p["prob_a"] + p["prob_b"] == pytest.approx(1) and p["pick"] == "a" and p["category"] == "Very Strong Favorite" and p["created_at"].endswith("Z")
    assert slate["matches"][1]["prediction"]["status"] == "unavailable" and "prob_a" not in slate["matches"][1]["prediction"]
    detail = get(f"matches/{slate['matches'][0]['id']}").json()
    assert detail["prediction"]["factors"][0]["name"] == "Opponent-adjusted strength" and len(detail["snapshots"]) == 1
    assert detail["prediction"]["analysis"]["team_a"]["form"]["10"]["n"] == 10
    history = get("history").json()
    assert len(history["predictions"]) == 1 and history["predictions"][0]["winner"] == "b"
    assert get("performance").json()["live"]["overall"]["n"] == 1
    assert get("status").json()["counts"]["settled"] == 1
    assert get("health").status_code == 200
    assert get("matches/999999").status_code == 404
    assert client.post("/api/v1/admin/cycle").status_code == 404  # off without a token
    monkeypatch.setattr(settings, "admin_token", "secret")
    assert client.post("/api/v1/admin/cycle", headers={"Authorization": "Bearer nope"}).status_code == 401
    # The static export must carry exactly the shapes the API serves.
    export.write(tmp_path / "out")
    for name in ("slate", "history", "performance", "status", f"matches/{slate['matches'][0]['id']}"):
        exported = json.loads((tmp_path / "out" / f"{name}.json").read_text())
        assert exported.keys() == get(name).json().keys()


def test_public_record(client, tmp_path):
    import csv
    path = tmp_path / "record" / "predictions.csv"
    assert export.record(path) == {"rows": 2}  # matches without a prediction are left out
    rows = {r["team_a"]: r for r in csv.DictReader(path.open())}
    assert rows["Squad03"]["winner"] == "Squad04" and rows["Squad11"]["winner"] == ""
    assert float(rows["Squad11"]["prob_a"]) > 0.7


def test_new_results_update_the_prediction(ready, history):
    put(feed(a="Squad05", b="Squad06"))
    predict.run_predictions()
    extra = league(n=1, days=1, end=NOW, seed=9)[0]
    extra.key_a, extra.key_b, extra.name_a, extra.name_b = "squad05", "squad07", "Squad05", "Squad07"
    extra.ids = {"kaggle_history": "new"}
    with db.session_scope() as s:
        store.sync_history(s, [*history, extra], [])
    assert predict.run_predictions()["stored"] == 1
    assert snapshots()[-1].trigger.startswith("New result for Squad05")


def test_a_model_trained_on_other_inputs_is_not_used(ready):
    assert predict.model_ready()
    path = settings.model_dir / "test.joblib"
    old = joblib.load(path)
    old["predictor"].meta["features"] = ["d_elo"]
    joblib.dump(old, path)
    assert not predict.model_ready()


def test_reasons_name_the_form_and_say_when_a_lineup_is_unknown():
    a, b = {"lineup": ("x",), "roster": 40.0, "new_faces": 1}, {"lineup": None, "roster": 0.0, "new_faces": 0}
    text = lambda x, y: predict._evidence_text("Current roster", x, y, "Alpha", "Bravo", {})  # noqa: E731
    assert text(b, b) is None and "no recent published lineup for Bravo" in text(a, b) and "current Alpha players rate 1540" in text(b, a).replace("Bravo", "Alpha")
    assert text(a, a) == "Rating of the five current players 1540 vs 1540; new players: 1 vs 1"
    form = {"form": {"30d": {"n": 0, "wins": 0, "expected": 0.0}, "90d": {"n": 4, "wins": 3, "expected": 2.2}}}
    assert predict._evidence_text("Recent form", form, form, "Alpha", "Bravo", {}) == \
        "Last 90 days: Alpha 3 of 4 won (2.2 expected), Bravo 3 of 4 (2.2 expected)"
