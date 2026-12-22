from autotft.charts import HEIGHT, PAD_BOTTOM, PAD_TOP, lp_chart, placement_chart, progress, weekly_chart
from autotft.places import TEAMS


def _games(places, day0=1):
    return [
        {"match_id": f"M{i}", "played_at": f"2026-12-{day0 + i:02d}T20:00+00:00", "place": p}
        for i, p in enumerate(places)
    ]


def test_placement_chart_puts_first_place_on_top_and_rolls_the_average():
    chart = placement_chart(_games([8, 1, 4, 5, 2, 3]))
    ys = {p["place"]: p["y"] for p in chart["points"]}
    assert ys[1] == PAD_TOP and ys[8] == HEIGHT - PAD_BOTTOM
    assert chart["table"][1]["average"] == 4.5 and chart["line_end"]["value"] == 3.83
    assert [p["match_id"] for p in chart["points"]][0] == "M0"  # oldest on the left
    assert placement_chart(_games([1, 2, 3])) is None
    teams = placement_chart(_games([4, 1, 2, 3, 1]), TEAMS)  # Double Up: the team's place, on its own scale
    ys = {p["place"]: p["y"] for p in teams["points"]}
    assert ys[1] == PAD_TOP and ys[4] == HEIGHT - PAD_BOTTOM and [g["label"] for g in teams["grid"]] == ["1", "2", "4"]


def test_lp_chart_reads_ladder_points_and_labels_divisions():
    history = [
        {"at": "2026-12-01T10:00:00+00:00", "tier": "GOLD", "division": "IV", "lp": 80, "games": 10},
        {"at": "2026-12-02T10:00:00+00:00", "tier": "GOLD", "division": "III", "lp": 20, "games": 11},
        {"at": "2026-12-03T10:00:00+00:00", "tier": "GOLD", "division": "III", "lp": 73, "games": 12},
    ]
    chart = lp_chart(history)
    assert chart["change"] == 93
    assert [g["label"] for g in chart["grid"]] == ["Gold IV", "Gold III", "Gold II"]
    assert chart["points"][0]["y"] > chart["points"][-1]["y"]
    assert lp_chart(history[:1]) is None


def test_weekly_chart_skips_thin_weeks():
    games = _games([1, 2, 5, 6], day0=7) + _games([7, 8], day0=14)  # Mon 7 to Thu 10, then Mon 14 and Tue 15
    chart = weekly_chart(games)
    assert [b["week"] for b in chart["bars"]] == ["2026-W50"]
    assert chart["bars"][0]["top4"] == 0.5
    assert progress([], []) is None
