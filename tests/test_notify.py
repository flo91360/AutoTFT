from autotft import notify


def test_notifications_go_to_the_sink_and_never_raise():
    seen = []
    notify.set_sink(lambda title, message: seen.append((title, message)))
    try:
        notify.notify("New patch", "19.2")
        assert seen == [("New patch", "19.2")]
        notify.set_sink(lambda title, message: 1 / 0)
        notify.notify("Still", "fine")  # a broken sink is ignored
    finally:
        notify.set_sink(None)
    notify.notify("No sink", "only logged")


def test_game_message():
    report = {"games": [{"placement": 2, "comp": {"name": "Jazz Jinx"}, "lp_delta": 35}], "focus": {"title": "You level too late"}}
    assert notify.game_message(report) == "Place 2 on Jazz Jinx, +35 LP. The game sheet is ready. Next focus: You level too late."
    assert notify.game_message({"games": [{"placement": 7, "comp": None}]}) == "Place 7 on an off-meta board. The game sheet is ready."
    assert notify.game_message(None) is None
