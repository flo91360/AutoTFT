"""Coach: metrics of a final board, Diamond+ baselines and the tips (fake data only)."""

from autotft.coach import baselines, coach_strengths, coach_tips, participant_metrics
from autotft.places import PLAYERS, TEAMS


def raw_board(placement, *, gold=5, last_round=30, units=8, level=8, items=2, components=0, stars=2):
    unit_list = []
    for i in range(units):
        names = ["TFT_Item_InfinityEdge"] * (items if i == 0 else 0) + ["TFT_Item_Component_BFSword"] * (components if i == 1 else 0)
        unit_list.append({"character_id": f"TFT19_Unit{i}", "tier": stars, "itemNames": names})
    return {"placement": placement, "level": level, "gold_left": gold, "last_round": last_round, "units": unit_list}


def base_from(rows):
    return baselines(participant_metrics(r, None) for r in rows)


def diamond_lobby():
    return [raw_board(p, last_round=40 - 2 * p, items=4) for p in range(1, 9)] * 3


def my_game(placement, places=PLAYERS, **kwargs):
    raw = raw_board(placement, **kwargs)
    return {"placement": placement, "place": places.of(placement), "metrics": participant_metrics(raw, None),
            "comp": {"tier": "S"}, "level_delta": 0.0}


def test_metrics_of_a_board():
    m = participant_metrics(raw_board(5, units=7, level=8, items=3, components=1, stars=1), None)
    assert m["empty_slots"] == 1 and m["items"] == 3 and m["components"] == 1 and m["upgraded"] == 0.0
    assert m["carry_full"] == 1 and participant_metrics(raw_board(5, items=2, components=1), None)["carry_full"] == 0


def test_a_full_tank_is_not_a_full_carry(gamedata):
    tank = {"character_id": "TFT19_Mordekaiser", "itemNames": ["TFT_Item_WarmogsArmor", "TFT_Item_BrambleVest", "TFT_Item_DragonsClaw"]}
    carry = {"character_id": "TFT19_Karthus", "itemNames": ["TFT_Item_RabadonsDeathcap", "TFT_Item_BlueBuff", "TFT_Item_BFSword"]}
    board = {"placement": 4, "level": 8, "units": [tank, carry]}
    assert participant_metrics(board, gamedata)["carry_full"] == 0  # two finished items and a component
    carry["itemNames"][2] = "TFT19_Item_PentakillEmblemItem"
    assert participant_metrics(board, gamedata)["carry_full"] == 1


def test_baselines_by_place_and_top4():
    base = base_from(diamond_lobby())
    assert base["1"]["last_round"] == 38 and base["8"]["last_round"] == 24
    assert base["top4"]["boards"] == 12


def test_tips_find_the_bad_habits():
    base = base_from(diamond_lobby())
    games = [my_game(p, gold=40, last_round=40 - 2 * p - 4, units=7, items=1, components=2, stars=1) for p in (5, 6, 7, 8, 8, 3)]
    # The habits most linked with the place first, six at most (the empty slots come seventh).
    assert [t["title"] for t in coach_tips(games, base)] == [
        "You die with gold in the bank", "Your carry ends without its three items",
        "You hold components instead of finishing items", "You finish games with fewer items",
        "Your units are less upgraded", "You go out early when the game goes wrong",
    ]
    assert coach_strengths(games, base) == ["Your late board has its 2-star 4- and 5-costs.", "You reach the level your place needs."]


def test_off_meta_boards_are_a_problem_only_when_they_do_worse():
    base = base_from(diamond_lobby())

    def games(own, meta):
        clean = [my_game(p, last_round=40 - 2 * p, items=4) for p in (*own, *meta)]
        return [{**g, "comp": None} if i < len(own) else g for i, g in enumerate(clean)]

    keys = [t["key"] for t in coach_tips(games((6, 7, 8, 5), (1, 2, 3, 4)), base)]
    assert keys == ["off_meta"]
    assert coach_tips(games((1, 2, 3, 4), (5, 6, 7, 8)), base) == []  # your own boards do better: nothing to fix


def test_no_tips_for_a_clean_player():
    base = base_from(diamond_lobby())
    games = [my_game(p, last_round=40 - 2 * p, items=4) for p in (1, 2, 3, 4, 5, 6)]
    assert coach_tips(games, base) == []
    assert "Your board is full at the end of your games." in coach_strengths(games, base)


def test_too_few_games_or_no_baseline():
    base = base_from(diamond_lobby())
    assert coach_tips([my_game(8)] * 3, base) == []
    assert coach_tips([my_game(8)] * 6, None) == []


def test_next_game_focus_tracks_one_number():
    from autotft.coach import next_game_focus

    tips = [
        {"title": "No number", "advice": "a", "weight": 3},
        {
            "title": "You die with gold in the bank",
            "advice": "Spend it.",
            "weight": 2,
            "focus": {"metric": "gold_left", "op": "<=", "target": 15, "label": "Gold left", "scope": "bottom"},
        },
    ]
    games = [  # newest first
        {"match_id": "c", "placement": 6, "place": 6, "metrics": {"gold_left": 30}},
        {"match_id": "b", "placement": 2, "place": 2, "metrics": {"gold_left": 50}},
        {"match_id": "a", "placement": 8, "place": 8, "metrics": {"gold_left": 4}},
    ]
    focus = next_game_focus(tips, games)
    assert focus["title"] == "You die with gold in the bank"
    assert [r["match_id"] for r in focus["games"]] == ["a", "b", "c"]  # oldest first
    assert [r["hit"] for r in focus["games"]] == [True, None, False]  # a top 4 does not count
    assert (focus["hits"], focus["checked"]) == (1, 2)
    assert "at most 15" in focus["goal"]
    assert next_game_focus(tips[:1], games) is None


def test_round_baselines():
    from autotft.coach import MIN_ROUND_BOARDS, round_baselines

    rows = [(30, 7, [["A", 2, ["x"]], ["B", 1, []]])] * MIN_ROUND_BOARDS + [(35, 9, [])] * 3 + [(0, 5, [])] * 30
    base = round_baselines(rows, None)
    assert list(base) == ["30"]  # round 35 has too few boards, 0 is no round
    assert base["30"]["level"] == 7 and base["30"]["value"] == 4 and base["30"]["items"] == 1


def test_tips_need_enough_games_and_a_sure_gap():
    base = base_from(diamond_lobby())
    # Gold left: 40 in two games, 0 in three. The average gap is large, its margin larger.
    games = [my_game(p, gold=g, last_round=40 - 2 * p, items=4) for p, g in ((5, 60), (6, 60), (7, 0), (8, 0), (8, 0))]
    held = []
    titles = [t["title"] for t in coach_tips(games + [my_game(1, items=4)], base, held_back=held)]
    assert "You die with gold in the bank" not in titles and "You die with gold in the bank" in held
    steady = [my_game(p, gold=40, last_round=40 - 2 * p, items=4) for p in (5, 6, 7, 8, 8)]
    tip = next(t for t in coach_tips(steady + [my_game(1, items=4)], base) if t["title"] == "You die with gold in the bank")
    assert tip["games"] == 5 and tip["margin"] == 0.0


def test_double_up_tips_speak_of_the_team():
    from autotft.coach import next_game_focus

    rows = [participant_metrics(r, None) for r in diamond_lobby()]
    base = baselines(rows, TEAMS)
    # Riot's places 5 and 6 are one team: its two boards make one average.
    assert base["5"] == base["6"] and base["5"]["boards"] == 6 and base["5"]["last_round"] == 29
    assert baselines(rows)["5"]["last_round"] == 30 and base["top4"]["boards"] == 12

    games = [my_game(p, TEAMS, last_round=40 - 2 * p, items=4) for p in (1, 7, 8, 7, 8, 3)]
    tips = coach_tips(games, base, places=TEAMS)
    last = next(t for t in tips if t["key"] == "last_places")
    assert last["title"] == "Your team ends last too often"
    assert "4 of your 6 games ended 4th (expected: 25%)" in last["evidence"] and "play for 2nd instead of 1st" in last["advice"]
    focus = next_game_focus([last], games, TEAMS)
    assert focus["goal"] == "Your team's place: at most 3" and [r["place"] for r in focus["games"]] == [2, 4, 4, 4, 4, 1]

    solo = [my_game(p, last_round=40 - 2 * p, items=4) for p in (1, 7, 8, 7, 8, 3)]
    last = next(t for t in coach_tips(solo, base_from(diamond_lobby())) if t["key"] == "last_places")
    assert last["title"] == "Too many 7th and 8th places" and "play for 4th instead of 1st" in last["advice"]

    held = [my_game(p, TEAMS, gold=40, last_round=40 - 2 * p, items=4) for p in (5, 6, 7, 8, 8)]
    gold = next(t for t in coach_tips(held + [my_game(1, TEAMS, items=4)], base, places=TEAMS) if t["key"] == "gold_left")
    assert gold["evidence"].startswith("In your 5 games outside the top 2 ")
