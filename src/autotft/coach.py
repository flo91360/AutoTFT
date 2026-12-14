"""Coach: why your games end where they do, and what to change. After the games only.

Each of your finished games is measured the same way as the Diamond+ games AutoTFT
collects: gold left, round reached, board filled, items finished, units upgraded.
Comparing them at the same placement points at habits, not luck: a bottom-4 finish with
30 gold left is a different problem from one with a full board and no items.
"""

from __future__ import annotations

import json
import math
import statistics
import zlib
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence

from autotft.gamedata.models import GameData

METRICS = (
    "gold_left", "last_round", "empty_slots", "items", "components", "upgraded", "level", "big_twostars",
)  # Set 19's match data has damage and eliminations at 0 for everyone: they are not compared
MIN_GAMES = 5  # your games before any tip
COACH_TIER = "DIAMOND"  # your games are measured against the games of this rank and above
MAX_TIPS = 6


RARITY_COST = {0: 1, 1: 2, 2: 3, 4: 4, 6: 5}  # Riot's unit rarity to shop cost


def _cost(unit: dict, gamedata: GameData | None) -> int:
    if gamedata is not None:
        return gamedata.champion_cost(unit["character_id"]) or 0
    return RARITY_COST.get(int(unit.get("rarity") or 0), 1)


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
    }


def _mean(values: Iterable[float]) -> float | None:
    values = list(values)
    return round(statistics.fmean(values), 3) if values else None


def baselines(participants: Iterable[dict]) -> dict:
    """Average of each metric by placement, plus over all top-4 boards, from high-elo games."""
    by_place: dict[int, list[dict]] = defaultdict(list)
    for metrics in participants:
        by_place[metrics["placement"]].append(metrics)
    out: dict[str, dict] = {}
    for place, rows in sorted(by_place.items()):
        out[str(place)] = {m: _mean(r[m] for r in rows) for m in METRICS} | {"boards": len(rows)}
    top4 = [r for p, rows in by_place.items() if p <= 4 for r in rows]
    out["top4"] = {m: _mean(r[m] for r in top4) for m in METRICS} | {"boards": len(top4)}
    return out


def baselines_from_store(
    conn,
    set_number: int,
    queue_id: int,
    gamedata: GameData | None,
    patches: Sequence[str],
    match_ids: Collection[str] | None = None,
) -> dict:
    """Baselines over the raw matches kept for these patches (only ``match_ids`` when given)."""
    marks = ",".join("?" * len(patches)) or "''"
    rows = conn.execute(
        "SELECT r.match_id, r.data FROM raw_matches r JOIN matches m ON m.match_id = r.match_id "
        f"WHERE m.kept = 1 AND m.set_number = ? AND m.queue_id = ? AND m.patch IN ({marks})",
        [set_number, queue_id, *patches],
    )

    def participants():
        for match_id, blob in rows:
            if match_ids is not None and match_id not in match_ids:
                continue
            match = json.loads(zlib.decompress(blob))
            for raw in (match.get("info") or {}).get("participants") or []:
                yield participant_metrics(raw, gamedata)

    return baselines(participants())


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
    if metric in ("item_match", "level_delta", "placement"):
        return game.get(metric)
    if metric == "meta_comp":
        return 1 if game.get("comp") else 0
    if metric == "top_comp":
        return 1 if (game.get("comp") or {}).get("tier") in ("S", "A") else 0
    return (game.get("metrics") or {}).get(metric)


BINARY_METRICS = {"meta_comp": "End the game on a meta comp", "top_comp": "Play an S or A comp"}


def _goal(focus: dict) -> str:
    if focus["metric"] in BINARY_METRICS:
        return BINARY_METRICS[focus["metric"]]
    bound = "at most" if focus["op"] == "<=" else "at least"
    scope = " (games outside the top 4)" if focus["scope"] == "bottom" else ""
    return f"{focus['label']}: {bound} {focus['target']:g}{scope}"


def next_game_focus(tips: Sequence[dict], games: Sequence[dict], *, track: int = FOCUS_GAMES) -> dict | None:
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
        rows.append({"match_id": game.get("match_id"), "placement": game["placement"], "value": value, "hit": hit})
    checked = [r for r in rows if r["hit"] is not None]
    return {
        "title": tip["title"],
        "advice": tip["advice"],
        **focus,
        "goal": _goal(focus),
        "games": rows,
        "hits": sum(bool(r["hit"]) for r in checked),
        "checked": len(checked),
    }

def _diffs(games: Sequence[dict], base: dict, metric: str) -> list[float]:
    """Per game: your value minus the Diamond+ average at the same placement."""
    return [
        g["metrics"][metric] - base[str(g["placement"])][metric]
        for g in games
        if str(g["placement"]) in base and base[str(g["placement"])].get(metric) is not None
    ]


def _gap(games: Sequence[dict], base: dict, metric: str) -> float | None:
    """Your average minus the Diamond+ average at the same placements."""
    return _mean(_diffs(games, base, metric))


MIN_TIP_GAMES = 5  # games a tip must rest on before it shows


def _margin(values: Sequence[float]) -> float:
    """Half-width of the 95% interval of the mean of ``values``."""
    if len(values) < 2:
        return math.inf
    return 1.96 * statistics.pstdev(values) / math.sqrt(len(values))


def _rate_sure(k: int, n: int, expected: float) -> bool:
    """Whether k out of n is surely above ``expected`` (one-sided, 95%)."""
    if not n:
        return False
    return (k / n - expected) / math.sqrt(expected * (1 - expected) / n) > 1.645


def _round_label(last_round: float) -> str:
    """Riot counts rounds from 1: stage 1 has 4 rounds, the next stages 7 each."""
    n = int(round(last_round))
    if n <= 4:
        return f"1-{n}"
    stage, rnd = divmod(n - 5, 7)
    return f"{stage + 2}-{rnd + 1}"


def coach_tips(
    games: Sequence[dict],
    base: dict | None,
    comps_report: Sequence[dict] = (),
    *,
    ref: str = "Diamond+",
    held_back: list[str] | None = None,
) -> list[dict]:
    """The habits that cost you the most, worst first. Each tip: title, evidence, advice, weight,
    and the number of games it rests on. Tips not sure yet go to ``held_back`` (their titles)."""
    if len(games) < MIN_GAMES or not base:
        return []
    tips: list[dict] = []
    bottom = [g for g in games if g["placement"] > 4]
    n = len(games)

    def add(
        weight: float,
        title: str,
        evidence: str,
        advice: str,
        focus: dict | None = None,
        *,
        games: int,
        values: Sequence[float] | None = None,
        sure: bool | None = None,
    ) -> None:
        """A tip shows only when it rests on MIN_TIP_GAMES games and the gap is sure: the 95%
        margin of the per-game gaps (``values``) does not reach 0, or ``sure`` for rates."""
        margin = _margin(values) if values is not None else None
        if values is not None:
            sure = abs(statistics.fmean(values)) > margin if values else False
        if games < MIN_TIP_GAMES or sure is False:
            held.append(title)
            return
        tip = {"weight": round(weight, 2), "title": title, "evidence": evidence, "advice": advice, "games": games}
        if margin is not None and math.isfinite(margin):
            tip["margin"] = round(margin, 2)
        if focus:
            tip["focus"] = focus
        tips.append(tip)

    held: list[str] = []

    # 1. Dying rich.
    if bottom:
        gold_bottom = _mean(g["metrics"]["gold_left"] for g in bottom)
        base_bottom = _mean(base[str(p)]["gold_left"] for p in range(5, 9) if str(p) in base)
        if gold_bottom is not None and base_bottom is not None and gold_bottom - base_bottom >= 8:
            add(
                (gold_bottom - base_bottom) / 10 * len(bottom) / n * 4,
                "You die with gold in the bank",
                f"In your {len(bottom)} bottom-4 games you were knocked out with {gold_bottom:.0f} gold on average; "
                f"{ref} players who finish 5th-8th keep {base_bottom:.0f}.",
                "Gold is worth nothing once you are out. Below 40 HP, stop saving: level or roll until the board "
                "is strong enough to win fights, and roll down fully when one more loss can kill you.",
                _focus("gold_left", "<=", round(base_bottom) + 5, "Gold left when you go out", scope="bottom"),
                games=len(bottom),
                values=_diffs(bottom, base, "gold_left"),
            )

    # 2. Going out early.
    if bottom:
        gap = _gap(bottom, base, "last_round")
        if gap is not None and gap <= -2:
            mine = _mean(g["metrics"]["last_round"] for g in bottom)
            add(
                -gap / 3 * len(bottom) / n * 4,
                "You go out early when the game goes wrong",
                f"In your bottom-4 games you are out around round {_round_label(mine)}, {-gap:.0f} rounds before "
                f"{ref} players at the same places.",
                "Stabilize sooner: from stage 3 put your strongest units on the board, even if they are not your "
                "final comp, and slam items instead of holding components. Lose streaks are fine before 3-2, "
                "not after.",
                _focus("last_round", ">=", round(mine - gap), "Round you go out at", scope="bottom"),
                games=len(bottom),
                values=_diffs(bottom, base, "last_round"),
            )

    # 3. Empty slots.
    empty = _mean(g["metrics"]["empty_slots"] for g in games)
    if empty is not None and empty >= 0.4:
        add(
            empty * 2.5,
            "Your board has empty slots",
            f"You end games with {empty:.1f} empty slot{'s' if empty >= 1.5 else ''} on average "
            f"({ref} top 4: {base['top4']['empty_slots'] or 0:.1f}).",
            "Every level is one more unit. Fill each slot, even with a 1-star unit that only adds a trait or a "
            "body to tank: an empty hex never helps a fight. Check the board after every level up.",
            _focus("empty_slots", "<=", 0, "Empty slots at the end"),
            games=n,
            values=[g["metrics"]["empty_slots"] for g in games],
        )

    # 4. Unfinished items.
    components = _gap(games, base, "components")
    if components is not None and components >= 0.7:
        add(
            components * 2,
            "You hold components instead of finishing items",
            f"You end with {components:.1f} more unfinished components than {ref} players at the same places.",
            "A finished item wins more fights than two components on the bench. Slam the best item your "
            "components make for a unit you will keep, and check the Items page for what your comp wants.",
            _focus("components", "<=", 1, "Unfinished components at the end"),
            games=n,
            values=_diffs(games, base, "components"),
        )

    # 5. Fewer items.
    items = _gap(games, base, "items")
    if items is not None and items <= -1.0:
        add(
            -items * 1.5,
            "You finish games with fewer items",
            f"You end with {-items:.1f} completed items fewer than {ref} players at the same places.",
            "Pick up the item orbs and carousel items, take item augments when your board is weak, and "
            "put the items on units you will keep so they are never stuck on the bench.",
            _focus("items", ">=", max(1, round(base["top4"]["items"] or 0)), "Completed items at the end"),
            games=n,
            values=_diffs(games, base, "items"),
        )

    # 5b. The carry's items.
    matches = [g["item_match"] for g in games if g.get("item_match") is not None]
    if len(matches) >= 3 and _mean(matches) < 1.8:
        add(
            (1.8 - _mean(matches)) * 3 + 0.5,
            "Your carry does not get the meta's items",
            f"Your carry held {_mean(matches):.1f} of its comp's top 3 items on average, over {len(matches)} games.",
            "Before the game, look up your comp's carry items on its sheet or the Items page, and hold the "
            "components for them. Build the other items for the tank or the second carry.",
            _focus("item_match", ">=", 2, "Meta top-3 items on your carry"),
            games=len(matches),
            values=[m - 3 for m in matches],
        )

    # 6. Upgrades.
    upgraded = _gap(games, base, "upgraded")
    if upgraded is not None and upgraded <= -0.1:
        add(
            -upgraded * 12,
            "Your units are less upgraded",
            f"{-upgraded * 100:.0f}% fewer of your units are 2-star or better than {ref} players at the same places.",
            "Before you level, buy the pairs you already hold. A 2-star carry beats one more 1-star unit. "
            "When you roll, stop at the gold you need to keep levelling on time.",
            _focus("upgraded", ">=", round(base["top4"]["upgraded"] or 0.5, 2), "Share of 2-star units or better"),
            games=n,
            values=_diffs(games, base, "upgraded"),
        )

    # 7. Level (from the comp report's level delta).
    levels = [g["level_delta"] for g in games if g.get("level_delta") is not None]
    if levels and _mean(levels) <= -0.3:
        add(
            -_mean(levels) * 4,
            "You level too late",
            f"You end {-_mean(levels):.1f} level below {ref} players at the same places.",
            "Level to 8 at 4-1 (4-2 at the latest) unless you play a reroll comp, and to 9 when the comp "
            "needs a 5-cost carry. Keep 50 gold from stage 3 so you level without breaking your economy.",
            _focus("level_delta", ">=", 0, f"Final level against {ref} at your place"),
            games=len(levels),
            values=levels,
        )

    # 8. Comp choice.
    off = [g for g in games if not g.get("comp")]
    if len(off) / n >= 0.25:
        add(
            len(off) / n * 6,
            "You play off-meta boards",
            f"{len(off)} of your {n} games ended on a board that matches no meta comp.",
            "Pick a meta comp that fits your first items and units by stage 3 and commit to it. "
            "Start with the comps under 'Learn these first' on the Comps page.",
            _focus("meta_comp", ">=", 1, "Games ended on a meta comp"),
            games=n,
            sure=True,
        )
    low_tier = [g for g in games if g.get("comp") and g["comp"]["tier"] in ("C", "D")]
    overall = _mean(g["placement"] for g in games)
    low_avg = _mean(g["placement"] for g in low_tier)
    if len(low_tier) >= 3 and len(low_tier) / n >= 0.3 and low_avg is not None and low_avg > overall:
        add(
            len(low_tier) / n * 5,
            "You play weaker comps",
            f"{len(low_tier)} of your games were on C or D tier comps, where you average {low_avg:.2f} "
            f"against {overall:.2f} overall.",
            "S and A comps forgive mistakes; C and D comps need a perfect game. Keep the low tiers for when "
            "the game hands you their exact units.",
            _focus("top_comp", ">=", 1, "Games on an S or A comp"),
            games=n,
            values=[g["placement"] - overall for g in low_tier],
        )
    for comp in comps_report:
        if comp["games"] >= 3 and comp["diff"] >= 0.75:
            items_note = (
                f" Your carry held {comp['item_match']:.1f} of its top 3 items: aim for {', '.join(comp['meta_items'])}."
                if comp.get("item_match") is not None and comp["item_match"] < 1.5 and comp.get("meta_items")
                else " Open its sheet and compare your units, items and level with it."
            )
            add(
                comp["diff"] * comp["games"] / n * 4,
                f"{comp['name']} goes worse for you than for the meta",
                f"You average {comp['my_avg']:.2f} over {comp['games']} games with it; the meta averages "
                f"{comp['meta_avg']:.2f}.",
                "Play it the way the meta does." + items_note,
                games=comp["games"],
                sure=comp["diff"] > comp.get("margin", 0),
            )

    # 8b. Late-game strength: 4- and 5-cost units at 2 stars.
    big = _gap(games, base, "big_twostars")
    if big is not None and big <= -0.6:
        add(
            -big * 3,
            "Your late board lacks 2-star 4- and 5-costs",
            f"You end with {-big:.1f} fewer 4- and 5-cost units at 2 stars than {ref} players at the same places.",
            "From level 8, roll for the 4-costs of your comp and keep their copies; a 2-star 4-cost carry wins "
            "more late fights than a wider board of 1-stars.",
            _focus("big_twostars", ">=", max(1, round(base["top4"].get("big_twostars") or 1)), "2-star 4- and 5-costs at the end"),
            games=n,
            values=_diffs(games, base, "big_twostars"),
        )

    # 9. 8th places.
    eighths = sum(g["placement"] >= 7 for g in games)
    if eighths / n >= 0.3:
        add(
            eighths / n * 5,
            "Too many 7th and 8th places",
            f"{eighths} of your {n} games ended 7th or 8th (expected: 25%).",
            "When the start goes badly, play for 4th instead of 1st: stop forcing your comp, take the strongest "
            "board you can find, and keep HP. A 4th place keeps LP; an 8th costs the most.",
            _focus("placement", "<=", 6, "Place"),
            games=n,
            sure=_rate_sure(eighths, n, 0.25),
        )

    tips.sort(key=lambda t: -t["weight"])
    if held_back is not None:
        held_back.extend(held)
    return tips[:MAX_TIPS]


def coach_strengths(games: Sequence[dict], base: dict | None, *, ref: str = "Diamond+") -> list[str]:
    """What already matches the reference players: worth keeping, and not worth worrying about."""
    if len(games) < MIN_GAMES or not base:
        return []
    out = []
    bottom = [g for g in games if g["placement"] > 4]
    if bottom and (gap := _gap(bottom, base, "gold_left")) is not None and gap <= 2:
        out.append(f"You spend your gold before going out, like {ref} players.")
    if bottom and (gap := _gap(bottom, base, "last_round")) is not None and gap >= -1:
        out.append(f"When a game goes wrong you survive as long as {ref} players at the same places.")
    if (gap := _gap(games, base, "upgraded")) is not None and gap >= -0.05:
        out.append(f"Your units are as upgraded as {ref} players' at the same places.")
    if (empty := _mean(g["metrics"]["empty_slots"] for g in games)) is not None and empty < 0.4:
        out.append("Your board is full at the end of your games.")
    if (gap := _gap(games, base, "components")) is not None and gap < 0.3:
        out.append("You finish your items instead of holding components.")
    levels = [g["level_delta"] for g in games if g.get("level_delta") is not None]
    if levels and abs(_mean(levels)) < 0.3:
        out.append(f"You reach the same level as {ref} players at the same places.")
    return out
