"""Meta quiz: short questions drawn from the patch's stats, with spaced repetition.

Questions: the carry's best items, who holds them early, the comp's tier and its level plan.
A right answer moves the question to the next box (seen again in 1, 3, 7, then 14 days), a
wrong one back to the first box (again today). Answers are kept in quiz.json on this computer.
All of it is learned before playing: nothing reads a game in progress.
"""

from __future__ import annotations

import json
import os
import random
from datetime import date, timedelta
from pathlib import Path

from autotft.favorites import STYLES, comp_style

INTERVALS = (0, 1, 3, 7, 14)  # days before a question comes back, by box
TIERS = ("S", "A", "B", "C", "D")


def _shuffled(question_id: str, right: str, wrong: list[str]) -> list[str]:
    choices = [right, *[w for w in dict.fromkeys(wrong) if w != right][:3]]
    random.Random(question_id).shuffle(choices)  # the same order each time the question shows
    return choices


def questions(stats: dict | None, name=lambda text: text) -> list[dict]:
    """Every question the stats can ask; ``name`` turns English names into the client's."""
    comps = [c for c in (stats or {}).get("comps", []) if not c.get("variant_of") and not c.get("low_sample")]
    comps = comps or [c for c in (stats or {}).get("comps", []) if not c.get("variant_of")]
    out: list[dict] = []
    item_pool = sorted({name(i["name"]) for c in comps for k in c.get("key_units", []) for i in k.get("items", [])})
    cheap_pool = sorted({name(u["name"]) for c in comps for u in c.get("units", []) if (u.get("cost") or 9) <= 2})
    for comp in comps:
        title = name(comp["name"])
        carry = comp.get("carry") or {}
        items = [name(i["name"]) for i in (carry.get("items") or [])[:3]]
        if len(items) == 3:
            right = ", ".join(sorted(items))
            rng = random.Random(f"items:{comp['id']}")
            wrong = []
            for _ in range(12):
                pick = sorted({*rng.sample(items, 2), rng.choice(item_pool)}) if len(item_pool) > 3 else []
                if len(pick) == 3:
                    wrong.append(", ".join(pick))
            if len(set(wrong) - {right}) >= 2:
                qid = f"items:{comp['id']}"
                out.append({
                    "id": qid, "comp": comp["id"], "kind": "Items",
                    "prompt": f"{title}: which three items does {name(carry['name'])} hold most often?",
                    "choices": _shuffled(qid, right, wrong), "answer": right,
                    "explain": f"{right}, on {name(carry['name'])}'s boards in this patch.",
                })
        holder = comp.get("early_holder") or {}
        if holder and not holder.get("self") and holder.get("name"):
            right = name(holder["name"])
            wrong = [c for c in cheap_pool if c != right and c != name(carry.get("name", ""))]
            random.Random(f"early:{comp['id']}").shuffle(wrong)
            if len(wrong) >= 3:
                qid = f"early:{comp['id']}"
                out.append({
                    "id": qid, "comp": comp["id"], "kind": "Early game",
                    "prompt": f"{title}: who holds {name(holder.get('carry') or 'the carry')}'s items before it shows up?",
                    "choices": _shuffled(qid, right, wrong), "answer": right,
                    "explain": f"{right}: " + "; ".join(holder.get("reasons") or ["the closest fit among the cheap champions"]) + ".",
                })
        if comp.get("tier") in TIERS:
            qid = f"tier:{comp['id']}"
            out.append({
                "id": qid, "comp": comp["id"], "kind": "Tier",
                "prompt": f"What tier is {title} in this patch?",
                "choices": list(TIERS[:4]) if comp["tier"] in TIERS[:4] else list(TIERS), "answer": comp["tier"],
                "explain": f"{comp['tier']}: average place {comp['avg_placement']:.2f} over {comp['games']} games.",
            })
        if comp.get("plan"):
            qid = f"plan:{comp['id']}"
            out.append({
                "id": qid, "comp": comp["id"], "kind": "Levels",
                "prompt": f"How does {title} level?",
                "choices": list(STYLES.values()), "answer": STYLES[comp_style(comp)],
                "explain": comp["plan"].get("detail") or comp["plan"].get("summary") or "",
            })
    return out


def load_progress(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def due(all_questions: list[dict], progress: dict, today: date | None = None) -> list[dict]:
    """The questions to ask today: never seen or due, the ones missed most recently first."""
    today = today or date.today()
    ready = [q for q in all_questions if date.fromisoformat((progress.get(q["id"]) or {}).get("due", "0001-01-01")) <= today]
    return sorted(ready, key=lambda q: ((progress.get(q["id"]) or {}).get("box", -1) == -1, (progress.get(q["id"]) or {}).get("box", 0)))


def record_answer(path: Path, question: dict, given: str, today: date | None = None) -> bool:
    """Save the answer; returns whether it was right."""
    today = today or date.today()
    progress = load_progress(path)
    entry = progress.get(question["id"]) or {"box": 0, "right": 0, "wrong": 0}
    right = given == question["answer"]
    entry["box"] = min(entry.get("box", 0) + 1, len(INTERVALS) - 1) if right else 0
    entry["right" if right else "wrong"] = entry.get("right" if right else "wrong", 0) + 1
    entry["due"] = (today + timedelta(days=INTERVALS[entry["box"]] if right else 0)).isoformat()
    progress[question["id"]] = entry
    _save(path, progress)
    return right


def summary(all_questions: list[dict], progress: dict, today: date | None = None) -> dict:
    ids = {q["id"] for q in all_questions}
    seen = [progress[i] for i in ids if i in progress]
    return {
        "total": len(ids),
        "due": len(due(all_questions, progress, today)),
        "learned": sum(1 for e in seen if e.get("box", 0) >= 3),
        "seen": len(seen),
    }
