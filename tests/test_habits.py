from datetime import datetime, timedelta, timezone

from autotft.habits import best_games, session_report, sessions

T0 = datetime(2026, 12, 7, 18, 0, tzinfo=timezone.utc)


def game(minutes, placement, **metrics):
    return {
        "played_at": (T0 + timedelta(minutes=minutes)).isoformat(timespec="minutes"),
        "placement": placement,
        "place": placement,
        "metrics": {"level": 8, "upgraded": 0.5, "big_twostars": 1, "items": 4, "components": 0, **metrics},
        "comp": {"name": "Jazz Jinx"} if placement <= 2 else None,
        "carry": "Jinx",
    }


def test_sessions_and_tilt():
    games = []
    for day in range(6):  # one session a day: a 1st, 2 bottom 4s, then an 8th
        start = day * 24 * 60
        games += [game(start, 1), game(start + 40, 5), game(start + 80, 6), game(start + 120, 8)]
    assert len(sessions(games)) == 6
    report = session_report(games)
    assert report["sessions"] == 6 and report["games_per_session"] == 4.0
    assert report["tilt"]["games"] == 6 and report["tilt"]["avg_placement"] == 8.0 and report["tilt"]["sure"]
    assert report["advice"].startswith("After two games in a row outside the top 4")
    assert [r["label"] for r in report["by_rank"]] == ["1st game", "2nd game", "3rd game", "4th game and later"]
    assert session_report(games[:6]) is None


def test_best_games_against_bottom_4s():
    top = [game(i * 60, 1 + i % 2, level=9, big_twostars=3) for i in range(6)]
    bottom = [game(1000 + i * 60, 5 + i % 4, level=7, big_twostars=0) for i in range(6)]
    report = best_games(top + bottom)
    rows = {r["label"]: r for r in report["rows"]}
    assert rows["Final level"]["top"] == "9.0" and rows["Final level"]["bottom"] == "7.0" and rows["Final level"]["sure"]
    assert rows["Ended on a meta comp"]["top"] == "100%" and report["comps"] == [("Jazz Jinx", 6)]
    assert best_games(top[:3] + bottom) is None
