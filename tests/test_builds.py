from autotft.gamedata.models import Champion, GameData, Item, Trait
from autotft.meta.boards import Board, TraitState, Unit
from autotft.meta.builds import comp_builds, find_comp, keep_ids
from autotft.meta.stats import _Names, comp_average, place_versus


def _gamedata():
    champions = {
        "Carry": Champion("Carry", "Carry", 4, ("Slayer",)),
        "Tank": Champion("Tank", "Tank", 2, ("Guard",)),
        "Five": Champion("Five", "Five", 5, ("Guard",)),
        "Other5": Champion("Other5", "Other Five", 5, ("Slayer",)),
    }
    return GameData(
        set_number=19,
        set_mutator="TFTSet19",
        set_name="Test",
        champions=champions,
        traits={"Slayer": Trait("Slayer", "Slayer"), "Guard": Trait("Guard", "Guard")},
        items={"Guard_Emblem": Item("Guard_Emblem", "Guard Emblem", kind="emblem")},
    )


def test_builds_split_by_flex_five_costs_and_emblems():
    gd = _gamedata()
    boards = []
    for i in range(60):
        units = [Unit("Carry", 2), Unit("Tank", 2)]
        if i % 3 == 0:
            units.append(Unit("Five", 1))  # Five: on a third of the boards, a flex unit
        elif i % 3 == 1:
            units.append(Unit("Carry", 1, ("Guard_Emblem",)))
        placement = 2 if i % 3 == 0 else 6
        boards.append(Board(f"M{i}", "p", placement, 8, "x", (), tuple(units), (TraitState("Slayer", 1, 1, 1, 2),)))
    freq = {"Carry": 1.0, "Tank": 1.0, "Five": 1 / 3}
    places = [b.placement for b in boards]
    rows = comp_builds(boards, freq, gd, comp_average(places), 0, place_versus, _Names(gd))
    by_key = {(tuple(u["id"] for u in r["units"]), tuple(t["id"] for t in r["emblems"])): r for r in rows}
    assert by_key[(("Five",), ())]["games"] == 20 and by_key[(("Five",), ())]["delta"] < 0
    assert by_key[((), ("Guard",))]["games"] == 20  # the Carry holding a Guard emblem
    assert ((), ()) not in by_key  # the plain boards are the comp itself


def test_a_renamed_comp_keeps_its_id():
    units = [{"id": "Carry", "frequency": 1.0}, {"id": "Tank", "frequency": 0.9}]
    previous = [{"id": "slayer-carry", "carry": {"id": "Carry"}, "units": units}]
    comps = [
        {"id": "guard-carry", "carry": {"id": "Carry"}, "units": units},
        {"id": "other", "carry": {"id": "Other5"}, "units": [{"id": "Other5", "frequency": 1.0}]},
    ]
    keep_ids(comps, previous)
    assert comps[0]["id"] == "slayer-carry" and comps[0]["also_known_as"] == ["guard-carry"]
    assert comps[1]["id"] == "other"
    # An id still in use is never given away.
    comps = [{"id": "slayer-carry", "carry": {"id": "Carry"}, "units": units}, {"id": "x", "carry": {"id": "Carry"}, "units": units}]
    keep_ids(comps, previous)
    assert [c["id"] for c in comps] == ["slayer-carry", "x"]


def test_comps_put_together_keep_their_links():
    units = [{"id": "Carry", "frequency": 1.0}, {"id": "Tank", "frequency": 0.9}, {"id": "Late", "frequency": 0.5}]
    apart = [{"id": "Late", "frequency": 1.0}, {"id": "Tank", "frequency": 1.0}, {"id": "Carry", "frequency": 0.8}]
    previous = [
        {"id": "slayer-carry", "carry": {"id": "Carry"}, "units": units, "also_known_as": ["older"]},
        {"id": "slayer-late", "carry": {"id": "Late"}, "units": apart},
        {"id": "gone", "carry": {"id": "X"}, "units": [{"id": "X", "frequency": 1.0}]},
    ]
    comps = [{"id": "slayer-carry", "carry": {"id": "Carry"}, "units": units}]
    keep_ids(comps, previous)
    assert comps[0]["also_known_as"] == ["older", "slayer-late"]
    assert find_comp(comps, "slayer-late") is comps[0] and find_comp(comps, "slayer-carry") is comps[0]
    assert find_comp(comps, "gone") is None and find_comp(comps, None) is None
