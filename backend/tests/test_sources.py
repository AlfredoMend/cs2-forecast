import io
import json
import tarfile
import zipfile
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from cs2ml.http import Http, SourceError
from cs2ml.names import map_name, player_key, split_player, team_key
from cs2ml.sources import kaggle, pandascore, valve
from cs2ml.sources.polymarket import fetch, parse_event, parse_score

NOW = datetime(2026, 12, 23, 9, tzinfo=timezone.utc)


def test_names():
    assert team_key("Team Vitality") == team_key("vitality") == "vitality"
    assert team_key("NAVI Junior") == team_key("Natus Vincere Junior")
    assert team_key("FC Famalicão Esports") == team_key("fc famalicao")
    assert team_key("Vitality Academy") != team_key("Vitality")
    assert player_key("ZywOo ") == player_key("zywoo")
    assert split_player("npl (Andrii Kukharskyi), UA") == ("npl", "Andrii Kukharskyi", "UA")
    assert map_name("de_dust2") == "Dust2" and map_name("Default") is None


@pytest.mark.parametrize("text,expected", [
    ("13-10,11-13,6-13|1-2|Bo3", (1, 2, [[13, 10], [11, 13], [6, 13]])),
    ("000-000,000-000|2-0|Bo3", (2, 0, None)),
    ("13-10|2-0|Bo3", (2, 0, None)),  # one map is missing, so the map list is not trusted
    ("", (None, None, None)), (None, (None, None, None)), ("live", (None, None, None))])
def test_parse_score(text, expected):
    assert parse_score(text) == expected


def event(**over):
    e = {"id": "77", "title": "Counter-Strike: Alpha vs Beta (BO3) - Big Cup", "startTime": "2026-12-23T12:00:00Z",
         "eventMetadata": {"pandascoreMatchId": 5, "league": "Big Cup", "tournament": "Playoffs", "leagueTier": "2"},
         "teams": [{"name": "Alpha", "logo": "https://x/alpha.png"}, {"name": "Beta", "logo": "https://x/counter-strike-image-1.png"}],
         "markets": [{"sportsMarketType": "moneyline", "outcomes": '["Alpha","Beta"]', "outcomePrices": '["0.61","0.39"]'}]}
    return e | over


def closed(prices):
    return [{"sportsMarketType": "moneyline", "outcomes": '["Alpha","Beta"]', "outcomePrices": json.dumps(prices), "closed": True}]


def test_scheduled_event():
    f = parse_event(event(), NOW)
    assert (f.uid, f.team_a, f.team_b, f.best_of, f.status, f.tier, f.market_prob_a) == ("ps:5", "Alpha", "Beta", 3, "scheduled", 2, 0.61)
    assert f.logo_a and f.logo_b is None  # the generic placeholder picture is not a team logo


@pytest.mark.parametrize("over,status,winner", [
    (dict(live=True, score="13-5|1-0|Bo3"), "live", None),
    (dict(ended=True, closed=True, score="13-5,13-7|2-0|Bo3", markets=closed(["1", "0"])), "finished", 0),
    (dict(ended=True, closed=True, score="13-5,13-7|2-0|Bo3", markets=closed(["0", "1"])), "unknown", None),  # feed contradicts itself
    (dict(closed=True, markets=closed(["0", "1"])), "finished", 1),  # older events have no score
    (dict(closed=True, markets=closed(["0.5", "0.5"])), "cancelled", None),
    (dict(ended=True, score="13-5|1-0|Bo3"), "unknown", None),  # stopped halfway
    (dict(startTime="2026-12-22T12:00:00Z"), "postponed", None),
    (dict(startTime="2026-12-10T12:00:00Z"), "unknown", None)])
def test_event_status(over, status, winner):
    f = parse_event(event(**over), NOW)
    assert (f.status, f.winner) == (status, winner)


@pytest.mark.parametrize("title", ["Counter-Strike: TBD vs Beta (BO3) - Cup", "Who wins the Major?", "Counter-Strike: Beta vs Beta (BO3) - Cup"])
def test_unusable_events_are_ignored(title):
    assert parse_event(event(title=title), NOW) is None


def test_schedule_follows_pages_and_rejects_layout_changes():
    seen = []

    def answer(request):
        q = dict(request.url.params)
        seen.append(q)
        if q["closed"] == "true":
            return httpx.Response(200, json={"events": []})
        if "after_cursor" not in q:
            return httpx.Response(200, json={"events": [event()], "next_cursor": "abc"})
        return httpx.Response(200, json={"events": [event(eventMetadata={"pandascoreMatchId": 6})]})

    http = Http(httpx.MockTransport(answer), sleep=lambda _: None)
    assert [f.uid for f in fetch(http, NOW, NOW + timedelta(days=1), NOW)] == ["ps:5", "ps:6"]
    assert len(seen) == 3
    with pytest.raises(SourceError):
        fetch(Http(httpx.MockTransport(lambda r: httpx.Response(200, json=[])), sleep=lambda _: None), NOW, NOW, NOW)


def test_pandascore():
    m = {"id": 5, "status": "finished", "begin_at": "2026-12-23T12:00:00Z", "number_of_games": 3, "winner_id": 2,
         "opponents": [{"opponent": {"id": 1, "name": "Alpha"}}, {"opponent": {"id": 2, "name": "Beta"}}],
         "results": [{"team_id": 2, "score": 2}, {"team_id": 1, "score": 0}], "league": {"name": "Big Cup"}, "tournament": {"name": "Final", "tier": "a"}}
    f = pandascore.parse_match(m)
    assert (f.uid, f.status, f.winner, f.score_a, f.score_b, f.tier) == ("ps:5", "finished", 1, 0, 2, 2)
    assert pandascore.parse_match(m | {"forfeit": True}).winner is None
    assert pandascore.parse_match(m | {"opponents": m["opponents"][:1]}) is None


def test_http_retries_then_gives_up():
    waits, answers = [], iter([httpx.Response(503), httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(200, json={"ok": 1})])
    http = Http(httpx.MockTransport(lambda r: next(answers)), sleep=waits.append)
    assert http.json("https://feed.test/x") == {"ok": 1}
    assert 7.0 in waits
    calls = []
    http = Http(httpx.MockTransport(lambda r: calls.append(1) or httpx.Response(403)), sleep=lambda _: None)
    with pytest.raises(SourceError, match="403"):
        http.json("https://feed.test/x")
    assert len(calls) == 1  # a refusal is respected, not hammered


def test_failed_download_keeps_the_old_file(tmp_path):
    dest = tmp_path / "a.zip"
    dest.write_bytes(b"good")
    with pytest.raises(SourceError):
        Http(httpx.MockTransport(lambda r: httpx.Response(500)), sleep=lambda _: None).download("https://feed.test/a", dest)
    assert dest.read_bytes() == b"good"


def test_kaggle_uses_scores_and_corrects_the_clock(tmp_path):
    head = "match_id,is_total,game_id,team1,team2,score1_match,score2_match,score1_game,score2_game,datetime,bestOf,map_name,tournament,team1_win\n"
    rows = ["9,True,,Alpha,Beta,0,2,,,2026-05-01 18:00:00,3,,Cup,1", "9,False,1,Alpha,Beta,0,2,7,13,2026-05-01 18:00:00,3,de_nuke,Cup,0",
            "9,False,2,Alpha,Beta,0,2,11,13,2026-05-01 18:00:00,3,de_mirage,Cup,0"]
    path = tmp_path / "h.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("cs2_all_tiers_games.csv", head + "\n".join(rows))
        for t in (1, 2, 3):
            z.writestr(f"cs2_tier{t}_games.csv", "match_id\n" + ("9\n" if t == 2 else ""))
    (m,) = kaggle.parse_history(path)
    assert m.winner == 1 and m.tier == 2  # the dataset's own win flag says otherwise and is known to be wrong
    assert m.ts == datetime(2026, 5, 1, 15, tzinfo=timezone.utc)
    assert [(x.name, x.rounds_a, x.rounds_b, x.winner) for x in m.maps] == [("Nuke", 7, 13, 1), ("Mirage", 11, 13, 1)]


def test_valve_rejects_a_changed_layout(tmp_path):
    path = tmp_path / "v.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        info = tarfile.TarInfo("repo/README.md")
        info.size = 2
        tar.addfile(info, io.BytesIO(b"hi"))
    with pytest.raises(SourceError):
        valve.parse(path)
