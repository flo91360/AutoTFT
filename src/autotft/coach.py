"""Coach: why your games end where they do, and what to change. After the games only.

Each of your finished games is measured the same way as the Diamond+ games AutoTFT
collects: gold left, round reached, board filled, items finished, units upgraded.
Comparing them at the same placement points at habits, not luck: a bottom-4 finish with
30 gold left is a different problem from one with a full board and no items.

Two rules keep the tips few and true. A tip shows only when fewer than 1 in 10 Diamond+
players would get it (``peers.py`` reads their games exactly like yours): a habit good
players share is not what costs you places. And the tips come in the order of how much
each habit goes with the place, measured on the same players' other games.
"""

from __future__ import annotations

import json
import math
import statistics
import zlib
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass

from autotft.gamedata.models import GameData
from autotft.places import PLAYERS, Places

METRICS = (
    "gold_left", "last_round", "empty_slots", "items", "components", "upgraded", "level", "big_twostars",
    "carry_full",
)  # Set 19's match data has damage and eliminations at 0 for everyone: they are not compared
CARRY_ITEMS = 3  # finished items a carry can hold
MIN_GAMES = 5  # your games before any tip
MIN_TIP_GAMES = 5  # games a tip must rest on before it shows
COACH_TIER = "DIAMOND"  # your games are measured against the games of this rank and above
MAX_TIPS = 6


RARITY_COST = {0: 1, 1: 2, 2: 3, 4: 4, 6: 5}  # Riot's unit rarity to shop cost


def _cost(unit: dict, gamedata: GameData | None) -> int:
    if gamedata is not None:
        return gamedata.champion_cost(unit["character_id"]) or 0
    return RARITY_COST.get(int(unit.get("rarity") or 0), 1)


def _carry_full(units: Sequence[dict], gamedata: GameData | None) -> bool:
    """Whether a unit holds three finished items that are not tank items: a carry with its slots full."""

    def counts(item: str) -> bool:
        if gamedata is None:
            return "Component" not in item
        return gamedata.item_kind(item) != "component" and not gamedata.is_tank_item(item)

    return any(sum(counts(item) for item in unit.get("itemNames") or []) >= CARRY_ITEMS for unit in units)


def participant_metrics(raw: dict, gamedata: GameData | None) -> dict:
    """What a final board says about how the game was played."""
    units = [u for u in raw.get("units") or [] if isinstance(u.get("character_id"), str)]
    if gamedata is not None:
        units = [u for u in units if gamedata.is_playable(u["character_id"])]
    level = int(raw.get("level") or 0)
    items = components = 0
    for unit in units:
        for item in unit.get("itemNames") or []:
            kind = gamedata.item_kind(item) if gamedata else ("component" if "Component" in item else "completed")
            if kind == "component":
                components += 1
            elif kind != "emblem":
                items += 1
    upgraded = [u for u in units if int(u.get("tier") or 1) >= 2]
    # 4- and 5-cost units at 2 stars or better: what wins the late game.
    big = [u for u in upgraded if _cost(u, gamedata) >= 4]
    return {
        "placement": int(raw.get("placement") or 8),
        "level": level,
        "gold_left": int(raw.get("gold_left") or 0),
        "last_round": int(raw.get("last_round") or 0),
        "empty_slots": max(level - len(units), 0),
        "items": items,
        "components": components,
        "upgraded": round(len(upgraded) / len(units), 3) if units else 0.0,
        "damage": int(raw.get("total_damage_to_players") or 0),
        "eliminated": int(raw.get("players_eliminated") or 0),
        "big_twostars": len(big),
        "carry_full": int(_carry_full(units, gamedata)),
    }


def _mean(values: Iterable[float]) -> float | None:
    values = list(values)
    return round(statistics.fmean(values), 3) if values else None


def baselines(participants: Iterable[dict], places: Places = PLAYERS) -> dict:
    """Average of each metric by Riot's place (1 to 8), plus over all top-4 boards, from high-elo
    games. In Double Up the two places of a team share the average of both."""
    by_place: dict[int, list[dict]] = defaultdict(list)
    for metrics in participants:
        by_place[places.of(metrics["placement"])].append(metrics)
    out: dict[str, dict] = {}
    for placement in range(1, 9):
        if rows := by_place.get(places.of(placement)):
            out[str(placement)] = {m: _mean(r[m] for r in rows) for m in METRICS} | {"boards": len(rows)}
    top4 = [r for place, rows in by_place.items() if place <= places.top for r in rows]
    out["top4"] = {m: _mean(r[m] for r in top4) for m in METRICS} | {"boards": len(top4)}
    return out


def read_participants(
    conn,
    set_number: int,
    queue_id: int,
    patches: Sequence[str],
    match_ids: Collection[str] | None = None,
) -> Iterator[tuple[str, dict]]:
    """``(match_id, participant)`` of the raw matches kept for these patches (only ``match_ids``
    when given), as Riot sent them."""
    marks = ",".join("?" * len(patches)) or "''"
    rows = conn.execute(
        "SELECT r.match_id, r.data FROM raw_matches r JOIN matches m ON m.match_id = r.match_id "
        f"WHERE m.kept = 1 AND m.set_number = ? AND m.queue_id = ? AND m.patch IN ({marks})",
        [set_number, queue_id, *patches],
    )
    for match_id, blob in rows:
        if match_ids is not None and match_id not in match_ids:
            continue
        match = json.loads(zlib.decompress(blob))
        for raw in (match.get("info") or {}).get("participants") or []:
            yield match_id, raw


MIN_ROUND_BOARDS = 20  # boards out at one round before it gets a baseline


def round_baselines(rows: Iterable[tuple[int, int, list]], gamedata: GameData | None) -> dict[str, dict]:
    """The average board of the players who went out at each round: level, board value (gold in
    units, cost times copies) and completed items. ``rows``: ``(last_round, level, units)`` with
    units as stored on boards (``[character_id, stars, items]``).

    Comparing with the players out at the same round, not only at the same place, removes the
    survivor bias: a 5th place out at 5-1 and one out at 5-6 did not face the same game."""
    by_round: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    for last_round, level, units in rows:
        if not last_round:
            continue
        value = items = 0
        for character_id, stars, held in units:
            if gamedata is not None and not gamedata.is_playable(character_id):
                continue
            cost = gamedata.champion_cost(character_id) if gamedata else 1
            value += (cost or 1) * {1: 1, 2: 3, 3: 9}.get(stars, 1)
            items += sum(
                1 for i in held
                if (gamedata.item_kind(i) if gamedata else "completed") not in ("component", "emblem")
            )
        by_round[int(last_round)].append((int(level or 0), value, items))
    out = {}
    for last_round, boards in sorted(by_round.items()):
        if len(boards) < MIN_ROUND_BOARDS:
            continue
        out[str(last_round)] = {
            "boards": len(boards),
            "level": _mean(b[0] for b in boards),
            "value": _mean(b[1] for b in boards),
            "items": _mean(b[2] for b in boards),
        }
    return out


def round_baselines_from_store(conn, set_number: int, queue_id: int, gamedata: GameData | None,
                               patches: Sequence[str], match_ids: Collection[str] | None = None) -> dict:
    marks = ",".join("?" * len(patches)) or "''"
    rows = conn.execute(
        "SELECT b.match_id, f.last_round, b.level, b.units FROM boards b "
        "JOIN finishes f ON f.match_id = b.match_id AND f.puuid = b.puuid "
        "JOIN matches m ON m.match_id = b.match_id "
        f"WHERE m.kept = 1 AND m.set_number = ? AND m.queue_id = ? AND m.patch IN ({marks})",
        [set_number, queue_id, *patches],
    )
    return round_baselines(
        ((r, lvl, json.loads(units)) for match_id, r, lvl, units in rows if match_ids is None or match_id in match_ids),
        gamedata,
    )


# -- tips ------------------------------------------------------------------------
FOCUS_GAMES = 10  # games the focus card tracks


def _focus(metric: str, op: str, target: float, label: str, *, scope: str = "all") -> dict:
    """One number to watch in the next games: ``metric`` must stay ``op`` ``target``.

    ``scope`` "bottom" only counts the games outside the top 4 (the habit only shows there).
    """
    return {"metric": metric, "op": op, "target": target, "label": label, "scope": scope}


def game_value(game: dict, metric: str) -> float | None:
    """A game's value for a focus metric: from its row on My games, or its end-of-game metrics."""
    if metric in ("level_delta", "place"):
        return game.get(metric)
    if metric == "meta_comp":
        return 1 if game.get("comp") else 0
    return (game.get("metrics") or {}).get(metric)


BINARY_METRICS = {
    "meta_comp": "End the game on a meta comp",
    "carry_full": "End with three finished items on your carry",
}


def _goal(focus: dict, places: Places) -> str:
    if focus["metric"] in BINARY_METRICS:
        return BINARY_METRICS[focus["metric"]]
    bound = "at most" if focus["op"] == "<=" else "at least"
    scope = f" (games outside the top {places.top})" if focus["scope"] == "bottom" else ""
    return f"{focus['label']}: {bound} {focus['target']:g}{scope}"


def next_game_focus(
    tips: Sequence[dict], games: Sequence[dict], places: Places = PLAYERS, *, track: int = FOCUS_GAMES
) -> dict | None:
    """The one habit to work on next game (the costliest tip that has a number), and how the last
    ``track`` games did on it, oldest first. Built from finished games only, before the next one."""
    tip = next((t for t in tips if t.get("focus")), None)
    if tip is None:
        return None
    focus = tip["focus"]
    rows = []
    for game in list(games)[:track][::-1]:
        value = game_value(game, focus["metric"])
        counts = value is not None and (focus["scope"] != "bottom" or game["placement"] > 4)
        hit = None
        if counts:
            hit = value <= focus["target"] if focus["op"] == "<=" else value >= focus["target"]
        rows.append({"match_id": game.get("match_id"), "place": game["place"], "value": value, "hit": hit})
    checked = [r for r in rows if r["hit"] is not None]
    return {
        "title": tip["title"],
        "advice": tip["advice"],
        **focus,
        "goal": _goal(focus, places),
        "games": rows,
        "hits": sum(bool(r["hit"]) for r in checked),
        "checked": len(checked),
    }


# -- the habits compared with the reference players ---------------------------------
@dataclass(frozen=True)
class Habit:
    """A number of the final board (``key``, one of METRICS) compared at the same place."""

    key: str
    worse: int  # 1: more is worse; -1: less is worse
    bottom: bool = False  # only read in the games outside the top 4


HABITS = (
    Habit("gold_left", 1, bottom=True),
    Habit("carry_full", -1),
    Habit("components", 1),
    Habit("big_twostars", -1),
    Habit("items", -1),
    Habit("level", -1),
    Habit("upgraded", -1),
    Habit("last_round", -1, bottom=True),
    Habit("empty_slots", 1),
)
# The order the tips show in: how well each habit, read on half of a player's games, tells the
# average place of the other half (190 players over 2,572 ranked games, December 2026: from 0.14 for
# the gold left to 0.08 for the level, nothing measurable for the last three habits). A comp that
# goes badly and the 7th and 8th places come last: they are results, not habits.
TIP_ORDER = (
    "gold_left", "carry_full", "components", "off_meta", "big_twostars", "items", "level",
    "upgraded", "last_round", "empty_slots", "comp", "last_places",
)
# Until enough reference players are known (see peers.py): the gap that 1 in 10 Diamond+ players
# goes beyond, and the usual share of off-meta games, from the same games.
DEFAULT_CUTS = {
    "gold_left": 7.5, "carry_full": -0.04, "components": 0.2, "big_twostars": -0.71, "items": -0.7, "level": -0.24,
    "upgraded": -0.08, "last_round": -1.05, "empty_slots": 0.05, "off_meta": 0.3,
}
DEFAULT_USUAL = {"off_meta": 0.12}


@dataclass(frozen=True)
class Reading:
    """One habit over a player's games: the average gap with the reference players at the same
    places, the player's own average, and the 95% margin of the gap."""

    gap: float
    mine: float
    games: int
    margin: float
    top: int = PLAYERS.top  # the last place of the top half, for the habits read outside it

    @property
    def theirs(self) -> float:
        return self.mine - self.gap

    @property
    def sure(self) -> bool:
        return self.games >= MIN_TIP_GAMES and abs(self.gap) > self.margin


def _margin(values: Sequence[float]) -> float:
    """Half-width of the 95% interval of the mean of ``values``."""
    if len(values) < 2:
        return math.inf
    return 1.96 * statistics.pstdev(values) / math.sqrt(len(values))


def read_habit(
    games: Sequence[dict], base: Mapping[str, dict], habit: Habit, places: Places = PLAYERS
) -> Reading | None:
    mine, gaps = [], []
    for game in games:
        theirs = (base.get(str(game["placement"])) or {}).get(habit.key)
        value = game["metrics"].get(habit.key)
        if theirs is None or value is None or (habit.bottom and game["placement"] <= 4):
            continue
        mine.append(value)
        gaps.append(value - theirs)
    if not gaps:
        return None
    return Reading(statistics.fmean(gaps), statistics.fmean(mine), len(gaps), _margin(gaps), places.top)


def _beyond(value: float, cut: float, worse: int) -> bool:
    """Whether ``value`` is on the bad side of 0 and further than ``cut``."""
    return value * worse > max(cut * worse, 0.0) + 1e-6


def off_meta_share(games: Sequence[dict]) -> float:
    return sum(not g.get("comp") for g in games) / len(games)


def _rate_sure(k: int, n: int, expected: float) -> bool:
    """Whether k games out of n are too many for luck at a rate of ``expected`` (less than 1 chance
    in 20)."""
    return sum(math.comb(n, i) * expected**i * (1 - expected) ** (n - i) for i in range(k, n + 1)) < 0.05


def _round_label(last_round: float) -> str:
    """Riot counts rounds from 1: stage 1 has 4 rounds, the next stages 7 each."""
    n = int(round(last_round))
    if n <= 4:
        return f"1-{n}"
    stage, rnd = divmod(n - 5, 7)
    return f"{stage + 2}-{rnd + 1}"


Advice = tuple[str, str, str, dict]  # title, evidence, advice, the number to watch next game


def _top4(base: Mapping[str, dict], metric: str) -> float:
    return (base.get("top4") or {}).get(metric) or 0.0


def _gold_left(r: Reading, base: Mapping[str, dict], ref: str) -> Advice:
    return (
        "You die with gold in the bank",
        f"In your {r.games} games outside the top {r.top} you were knocked out with {r.mine:.0f} gold on average; "
        f"{ref} players at the same places keep {r.theirs:.0f}.",
        "Gold is worth nothing once you are out. Below 40 HP, stop saving: level or roll until the board "
        "is strong enough to win fights, and roll down fully when one more loss can kill you.",
        _focus("gold_left", "<=", round(r.theirs) + 5, "Gold left when you go out", scope="bottom"),
    )


def _full_carry(r: Reading, base: Mapping[str, dict], ref: str) -> Advice:
    return (
        "Your carry ends without its three items",
        f"One of your units held three finished damage items in {r.mine:.0%} of your games; {ref} players at "
        f"the same places: {r.theirs:.0%}.",
        "Which three matters much less than having three. Finish items as soon as you have the components, "
        "stack them on one unit, and move them to your final carry when it comes.",
        _focus("carry_full", ">=", 1, "Three finished items on your carry"),
    )


def _components(r: Reading, base: Mapping[str, dict], ref: str) -> Advice:
    return (
        "You hold components instead of finishing items",
        f"You end with {r.mine:.1f} unfinished components on average; {ref} players at the same places: "
        f"{r.theirs:.1f}.",
        "A finished item wins more fights than two components on the bench. Slam the best item your "
        "components make for a unit you will keep, and check the Items page for what your comp wants.",
        _focus("components", "<=", 1, "Unfinished components at the end"),
    )


def _level(r: Reading, base: Mapping[str, dict], ref: str) -> Advice:
    return (
        "You level too late",
        f"You end {-r.gap:.1f} level below {ref} players at the same places.",
        "Level to 8 at 4-1 (4-2 at the latest) unless you play a reroll comp, and to 9 when the comp "
        "needs a 5-cost carry. Keep 50 gold from stage 3 so you level without breaking your economy.",
        _focus("level_delta", ">=", 0, f"Final level against {ref} at your place"),
    )


def _big_twostars(r: Reading, base: Mapping[str, dict], ref: str) -> Advice:
    return (
        "Your late board lacks 2-star 4- and 5-costs",
        f"You end with {-r.gap:.1f} fewer 4- and 5-cost units at 2 stars than {ref} players at the same places.",
        "From level 8, roll for the 4-costs of your comp and keep their copies; a 2-star 4-cost carry wins "
        "more late fights than a wider board of 1-stars.",
        _focus("big_twostars", ">=", max(1, round(_top4(base, "big_twostars"))), "2-star 4- and 5-costs at the end"),
    )


def _items(r: Reading, base: Mapping[str, dict], ref: str) -> Advice:
    return (
        "You finish games with fewer items",
        f"You end with {-r.gap:.1f} completed items fewer than {ref} players at the same places.",
        "Pick up the item orbs and carousel items, take item augments when your board is weak, and "
        "put the items on units you will keep so they are never stuck on the bench.",
        _focus("items", ">=", max(1, round(_top4(base, "items"))), "Completed items at the end"),
    )


def _upgraded(r: Reading, base: Mapping[str, dict], ref: str) -> Advice:
    return (
        "Your units are less upgraded",
        f"{r.mine:.0%} of your units are 2-star or better; {ref} players at the same places: {r.theirs:.0%}.",
        "Before you level, buy the pairs you already hold. A 2-star carry beats one more 1-star unit. "
        "When you roll, stop at the gold you need to keep levelling on time.",
        _focus("upgraded", ">=", round(_top4(base, "upgraded") or 0.5, 2), "Share of 2-star units or better"),
    )


def _last_round(r: Reading, base: Mapping[str, dict], ref: str) -> Advice:
    return (
        "You go out early when the game goes wrong",
        f"In your games outside the top {r.top} you are out around round {_round_label(r.mine)}, {-r.gap:.0f} rounds before "
        f"{ref} players at the same places.",
        "Stabilize sooner: from stage 3 put your strongest units on the board, even if they are not your "
        "final comp, and slam items instead of holding components. Lose streaks are fine before 3-2, "
        "not after.",
        _focus("last_round", ">=", round(r.theirs), "Round you go out at", scope="bottom"),
    )


def _empty_slots(r: Reading, base: Mapping[str, dict], ref: str) -> Advice:
    return (
        "Your board has empty slots",
        f"You end games with {r.mine:.1f} empty slots on average; {ref} players at the same places: {r.theirs:.1f}.",
        "Every level is one more unit. Fill each slot, even with a 1-star unit that only adds a trait or a "
        "body to tank: an empty hex never helps a fight. Check the board after every level up.",
        _focus("empty_slots", "<=", 0, "Empty slots at the end"),
    )


ADVICE: dict[str, Callable[[Reading, Mapping[str, dict], str], Advice]] = {
    "gold_left": _gold_left,
    "carry_full": _full_carry,
    "components": _components,
    "level": _level,
    "big_twostars": _big_twostars,
    "items": _items,
    "upgraded": _upgraded,
    "last_round": _last_round,
    "empty_slots": _empty_slots,
}


def coach_tips(
    games: Sequence[dict],
    base: dict | None,
    comps_report: Sequence[dict] = (),
    places: Places = PLAYERS,
    *,
    ref: str = "Diamond+",
    held_back: list[str] | None = None,
) -> list[dict]:
    """The habits to change, the ones most linked with the place first. Each tip: key, title,
    evidence, advice, and the number of games it rests on. Tips not sure yet go to ``held_back``
    (their titles)."""
    if len(games) < MIN_GAMES or not base:
        return []
    players = base.get("players") or {}
    cuts = {**DEFAULT_CUTS, **(players.get("cuts") or {})}
    usual = {**DEFAULT_USUAL, **(players.get("usual") or {})}
    common = set(players.get("too_common") or ())
    n = len(games)
    tips: list[dict] = []
    held: list[str] = []

    def add(key: str, title: str, evidence: str, advice: str, focus: dict | None = None, *,
            games: int, sure: bool, margin: float | None = None) -> None:
        if key in common:  # most reference players would get it: it says nothing about you
            return
        if not sure or games < MIN_TIP_GAMES:
            held.append(title)
            return
        tip = {"key": key, "title": title, "evidence": evidence, "advice": advice, "games": games}
        if margin is not None and math.isfinite(margin):
            tip["margin"] = round(margin, 2)
        if focus:
            tip["focus"] = focus
        tips.append(tip)

    # 1. Habits of the final board, each one worse than 9 in 10 reference players.
    for habit in HABITS:
        reading = read_habit(games, base, habit, places)
        if reading is None or not _beyond(reading.gap, cuts[habit.key], habit.worse):
            continue
        title, evidence, advice, focus = ADVICE[habit.key](reading, base, ref)
        add(habit.key, title, evidence, advice, focus, games=reading.games, sure=reading.sure, margin=reading.margin)

    # 2. The comps you play. Boards of your own that do as well as the meta's need no advice.
    on_meta = [g["place"] for g in games if g.get("comp")]
    own = [g["place"] for g in games if not g.get("comp")]
    if own and _beyond(len(own) / n, cuts["off_meta"], 1) and (
        not on_meta or statistics.fmean(own) > statistics.fmean(on_meta)
    ):
        against = f", against {statistics.fmean(on_meta):.2f} on meta comps" if on_meta else ""
        add(
            "off_meta",
            "You play off-meta boards",
            f"{len(own)} of your {n} games ended on a board that matches no meta comp (average "
            f"{statistics.fmean(own):.2f}{against}).",
            "Pick a meta comp that fits your first items and units by stage 3 and commit to it. "
            "Start with the comps under 'Learn these first' on the Comps page.",
            _focus("meta_comp", ">=", 1, "Games ended on a meta comp"),
            games=n,
            sure=_rate_sure(len(own), n, max(usual["off_meta"], 0.05)),
        )
    for comp in comps_report:
        if comp["games"] >= 3 and comp["diff"] >= places.gap(0.75):
            add(
                "comp",
                f"{comp['name']} goes worse for you than for the meta",
                f"You average {comp['my_avg']:.2f} over {comp['games']} games with it; the meta averages "
                f"{comp['meta_avg']:.2f}.",
                "Play it the way the meta does: open its sheet and compare your units, items and level with it.",
                games=comp["games"],
                sure=comp["diff"] > comp.get("margin", 0),
            )

    # 3. The result itself, when nothing above explains it.
    last = sum(g["placement"] >= 7 for g in games)
    if last / n >= 0.3:
        teams = places.last < 8
        add(
            "last_places",
            "Your team ends last too often" if teams else "Too many 7th and 8th places",
            f"{last} of your {n} games ended {'4th' if teams else '7th or 8th'} (expected: 25%).",
            f"When the start goes badly, play for {places.top}{'nd' if teams else 'th'} instead of 1st: stop forcing your "
            f"comp, take the strongest board you can find, and keep HP. That place keeps LP; {'the last' if teams else 'an 8th'} "
            "costs the most.",
            _focus("place", "<=", places.last * 3 // 4, "Your team's place" if teams else "Place"),
            games=n,
            sure=_rate_sure(last, n, 0.25),
        )

    if held_back is not None:
        held_back.extend(held)
    tips.sort(key=lambda tip: TIP_ORDER.index(tip["key"]))
    return tips[:MAX_TIPS]


STRENGTHS = {
    "gold_left": "You spend your gold before going out",
    "carry_full": "Your carry gets its three finished items",
    "components": "You finish your items instead of holding components",
    "level": "You reach the level your place needs",
    "big_twostars": "Your late board has its 2-star 4- and 5-costs",
    "items": "You finish as many items",
    "upgraded": "Your units are as upgraded",
    "last_round": "You survive as long when a game goes wrong",
    "empty_slots": "Your board is full at the end of your games",
}


def coach_strengths(games: Sequence[dict], base: dict | None) -> list[str]:
    """The habits where you do at least as well as the median reference player at the same places:
    worth keeping, and not worth worrying about."""
    if len(games) < MIN_GAMES or not base:
        return []
    usual = (base.get("players") or {}).get("usual") or {}
    out = []
    for habit in HABITS:
        reading = read_habit(games, base, habit)
        if reading is None or reading.games < MIN_TIP_GAMES:
            continue
        if reading.gap * habit.worse <= (usual.get(habit.key) or 0.0) * habit.worse:
            out.append(f"{STRENGTHS[habit.key]}.")
    return out
