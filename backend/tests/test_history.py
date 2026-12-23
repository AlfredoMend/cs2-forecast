from datetime import datetime, timedelta, timezone

from cs2ml.features import detail_ts
from cs2ml.merge import Aliases, learn_from_rosters, merge
from cs2ml.records import MapResult, RawMatch

T = datetime(2026, 6, 1, 15, tzinfo=timezone.utc)
A, B = [f"a{i}" for i in range(5)], [f"b{i}" for i in range(5)]


def raw(source="kaggle_history", ext="1", ts=T, a="Zulu", b="Alpha", winner=0, **kw):
    return RawMatch(source, ext, ts, kw.pop("precise", True), a, b, winner, **kw)


def test_same_match_from_three_feeds_becomes_one():
    detailed = raw(score_a=2, score_b=1, best_of=3, maps=[MapResult(1, "Nuke", 13, 4, 0)])
    official = raw("valve_vrs", "2024_08_06:4", T.replace(hour=0), a="Alpha", b="Zulu", winner=1, precise=False, roster_a=B, roster_b=A)
    feed = raw("polymarket", "ps:1", T + timedelta(minutes=20), a="Team Zulu", b="Alpha", score_a=2, score_b=1, best_of=3)
    (m,), _ = merge(Aliases(), [detailed], [official], [feed])
    assert set(m.ids) == {"kaggle_history", "valve_vrs", "polymarket"}
    # Teams are stored in alphabetical order, whatever order the feeds used, and everything else turns with them.
    assert (m.key_a, m.key_b, m.winner, m.score_a, m.score_b) == ("alpha", "zulu", 1, 1, 2)
    assert (m.roster_a, m.roster_b) == (B, A)
    assert (m.maps[0].rounds_a, m.maps[0].rounds_b, m.maps[0].winner) == (4, 13, 1)


def test_rematches_and_conflicting_results_stay_apart():
    merged, _ = merge(Aliases(), [raw()], [raw("polymarket", "x", T + timedelta(days=3))], [raw("pandascore", "y", winner=1)])
    assert len(merged) == 3


def test_undated_vetoes_never_create_a_match_and_show_matches_are_dropped():
    merged, stats = merge(Aliases(), [raw(event="BetBoom Streamers Battle")], [raw("kaggle_veto", "5", precise=False)])
    assert merged == [] and stats == {"exhibition_skipped": 1, "dropped:kaggle_veto": 1}


def test_alias_needs_repeated_roster_evidence():
    def pair(day, name):
        return (raw(ext=str(day), ts=T + timedelta(days=day), a="Alpha", b=name, roster_a=A, roster_b=B),
                raw("valve_vrs", f"2024_08_06:{day}", (T + timedelta(days=day)).replace(hour=0), a="Alpha", b="Bravo Five", precise=False, roster_a=A, roster_b=B))
    one, two = pair(0, "B5"), pair(9, "B5")
    once = Aliases()
    learn_from_rosters(once, [one[0]], [one[1]])
    assert once.resolve("B5") == "b5"
    twice = Aliases()
    learn_from_rosters(twice, [one[0], two[0]], [one[1], two[1]])
    assert twice.resolve("B5") == twice.resolve("Bravo Five")


def test_results_are_only_available_after_the_match():
    exact = merge(Aliases(), [raw(best_of=3)])[0][0]
    assert exact.available_ts >= T + timedelta(hours=3)
    day_only = merge(Aliases(), [raw("valve_vrs", "2024_08_06:1", T.replace(hour=0), precise=False)])[0][0]
    assert day_only.available_ts > T.replace(hour=0) + timedelta(hours=33)


def test_a_match_only_valve_lists_counts_from_the_day_it_was_listed():
    late = raw("valve_vrs", "2026_07_06:9", T.replace(hour=0), precise=False, roster_a=A, roster_b=B)
    (m,), _ = merge(Aliases(), [late])
    assert m.available_ts == detail_ts(m, []) == datetime(2026, 7, 7, tzinfo=timezone.utc)
    (m,), _ = merge(Aliases(), [raw("polymarket", "x", a="Zulu", b="Alpha", best_of=3)], [late])  # a feed had the result the same day
    assert m.available_ts < T + timedelta(days=1) and detail_ts(m, []) == datetime(2026, 7, 7, tzinfo=timezone.utc)
