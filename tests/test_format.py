from datetime import datetime, timedelta, timezone

from autotft.meta.stats import build_stats
from autotft.web import format as fmt
from autotft.web.app import icon_index

from conftest import synthetic_boards

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def before(**delta) -> str:
    return (NOW - timedelta(**delta)).isoformat()


def after(**delta) -> str:
    return (NOW + timedelta(**delta)).isoformat()


def test_numbers():
    assert fmt.percent(0.4567) == "46%" and fmt.percent(None) == "–"
    assert fmt.placement(4.126) == "4.13" and fmt.delta(-0.25) == "-0.25" and fmt.delta(0.5) == "+0.50"
    assert fmt.margin(0.123) == "± 0.12" and fmt.margin(None) == ""
    assert fmt.number(14400) == "14,400" and fmt.number(None) == "–"


def test_ages_read_in_a_few_characters():
    assert fmt.ago(before(seconds=20), NOW) == "just now"
    assert fmt.ago(before(minutes=12), NOW) == "12 min ago"
    assert fmt.ago(before(hours=3, minutes=10), NOW) == "3 h ago"
    assert fmt.ago(before(days=1), NOW) == "1 day ago"
    assert fmt.ago(before(days=3), NOW) == "3 days ago"
    assert fmt.ago(None, NOW) == "never" and fmt.ago("not a date", NOW) == "never"
    assert fmt.ago("2026-12-08T11:00:00", NOW) == "1 h ago"  # no time zone: UTC
    assert fmt.until(after(hours=2), NOW) == "in 2 h" and fmt.until(after(seconds=5), NOW) == "any minute now"
    assert fmt.until(None, NOW) == ""
    assert fmt.when("2026-12-08T13:30:00+01:00") == "2026-12-08 12:30 UTC"


def test_fresh_data():
    assert fmt.fresh(before(hours=2), NOW)
    assert not fmt.fresh(before(hours=30), NOW)
    assert not fmt.fresh(None, NOW)


def test_initials_for_missing_portraits():
    assert fmt.initials("Dr. Mundo") == "DM"
    assert fmt.initials("Kai'Sa") == "KS"
    assert fmt.initials("Ahri") == "Ah"
    assert fmt.initials("Akali (K/DA)") == "AK"
    assert fmt.initials("") == "?" and fmt.initials(None) == "?"


def test_plan_labels():
    assert fmt.plan_label({"style": "fast9", "summary": "Fast 9"}) == "Fast 9"
    assert fmt.plan_label({"style": "standard", "summary": "Level 8 roll down"}) == "Lvl 8 roll"
    assert fmt.plan_label({"style": "reroll", "summary": "Reroll at level 6"}) == "Reroll lvl 6"
    assert fmt.plan_label({"style": "reroll", "summary": "Reroll"}) == "Reroll"
    assert fmt.plan_label(None) == ""


def test_placement_bars():
    assert fmt.place_position(1.0) == 0.0 and fmt.place_position(8.0) == 100.0
    assert fmt.place_position(4.5) == 50.0 and fmt.place_position(None) == 50.0
    assert fmt.place_position(0.2) == 0.0 and fmt.place_position(9) == 100.0  # kept on the bar
    assert fmt.place_span(0.35) == 10.0 and fmt.place_span(None) == 0.0 and fmt.place_span(5) == 100.0
    assert [fmt.place_class(v) for v in (3.2, 4.0, 4.3, 4.9, None)] == ["good", "good", "fine", "weak", ""]


def test_icons_by_name_for_my_games(gamedata):
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    items, champions = icon_index(stats, gamedata)
    assert items["Rabadon's Deathcap"].endswith(".png") and items["B.F. Sword"].endswith(".png")
    assert champions["Karthus"]["cost"] == 4 and champions["Karthus"]["icon"].endswith(".png")
    items, champions = icon_index(stats, None)  # no game data file yet: the meta's own items and units
    assert "Rabadon's Deathcap" in items and "Karthus" in champions
    assert icon_index(None, None) == ({}, {})
