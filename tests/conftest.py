"""Synthetic Set 19 data shaped like CommunityDragon and TFT-MATCH-V1 payloads."""

from __future__ import annotations

import html
import random
import re
from collections import Counter

import httpx
import pytest

from autotft.gamedata.cdragon import parse_gamedata
from autotft.meta.boards import Board, parse_participant, patch_from_version
from autotft.riot.client import RiotClient
from autotft.riot.ratelimit import RateLimiter


def text(response) -> str:
    """A page as the tests read it: without the mode every link carries (test_pages checks that)."""
    assert response.status_code == 200, response.text
    return re.sub(r'[?&]mode=(?:solo|doubleup)(?=["#])', "", html.unescape(response.text))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """A test never reaches a real site: only this computer, and the answers it makes up."""
    send, send_async = httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request

    def refused(request: httpx.Request) -> bool:
        return request.url.host not in ("127.0.0.1", "localhost")

    def handle(self, request):
        if refused(request):
            raise httpx.ConnectError(f"no network in tests ({request.url.host})", request=request)
        return send(self, request)

    async def handle_async(self, request):
        if refused(request):
            raise httpx.ConnectError(f"no network in tests ({request.url.host})", request=request)
        return await send_async(self, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)


SET = 19
VERSION = "Version 16.24.712.3453 (Dec 01 2026/12:00:00) [PUBLIC] <Releases/16.24>"

TRAITS = {
    "TFT19_Pentakill": ("Pentakill", (3, 5, 7)),
    "TFT19_KDA": ("K/DA", (3, 5, 7)),
    "TFT19_Bruiser": ("Bruiser", (2, 4, 6)),
    "TFT19_Sniper": ("Sniper", (2, 4)),
    "TFT19_Mystic": ("Mystic", (2, 4)),
    "TFT19_Maestro": ("Maestro", (1,)),
}

CHAMPIONS = {
    "TFT19_Karthus": ("Karthus", 4, ["Pentakill", "Mystic"]),
    "TFT19_Mordekaiser": ("Mordekaiser", 3, ["Pentakill", "Bruiser"]),
    "TFT19_Yorick": ("Yorick", 1, ["Pentakill", "Bruiser"]),
    "TFT19_Olaf": ("Olaf", 2, ["Pentakill", "Bruiser"]),
    "TFT19_Kayle": ("Kayle", 5, ["Pentakill", "Sniper"]),
    "TFT19_Ahri": ("Ahri", 4, ["K/DA", "Mystic"]),
    "TFT19_Evelynn": ("Evelynn", 3, ["K/DA", "Bruiser"]),
    "TFT19_Kaisa": ("Kai'Sa", 2, ["K/DA", "Sniper"]),
    "TFT19_Akali": ("Akali", 1, ["K/DA", "Sniper"]),
    "TFT19_Seraphine": ("Seraphine", 5, ["K/DA", "Mystic"]),
    "TFT19_Jhin": ("Jhin", 1, ["Sniper", "Maestro"]),
    "TFT19_Sona": ("Sona", 7, ["Mystic"]),
}

COMPONENTS = {
    "TFT_Item_BFSword": "B.F. Sword",
    "TFT_Item_RecurveBow": "Recurve Bow",
    "TFT_Item_NeedlesslyLargeRod": "Needlessly Large Rod",
    "TFT_Item_TearOfTheGoddess": "Tear of the Goddess",
    "TFT_Item_ChainVest": "Chain Vest",
    "TFT_Item_NegatronCloak": "Negatron Cloak",
    "TFT_Item_GiantsBelt": "Giant's Belt",
    "TFT_Item_SparringGloves": "Sparring Gloves",
    "TFT_Item_Spatula": "Spatula",
}

COMPLETED = {
    "TFT_Item_InfinityEdge": ("Infinity Edge", ["TFT_Item_BFSword", "TFT_Item_SparringGloves"]),
    "TFT_Item_GuinsoosRageblade": ("Guinsoo's Rageblade", ["TFT_Item_RecurveBow", "TFT_Item_NeedlesslyLargeRod"]),
    "TFT_Item_RabadonsDeathcap": ("Rabadon's Deathcap", ["TFT_Item_NeedlesslyLargeRod", "TFT_Item_NeedlesslyLargeRod"]),
    "TFT_Item_JeweledGauntlet": ("Jeweled Gauntlet", ["TFT_Item_NeedlesslyLargeRod", "TFT_Item_SparringGloves"]),
    "TFT_Item_BlueBuff": ("Blue Buff", ["TFT_Item_TearOfTheGoddess", "TFT_Item_TearOfTheGoddess"]),
    "TFT_Item_WarmogsArmor": ("Warmog's Armor", ["TFT_Item_GiantsBelt", "TFT_Item_GiantsBelt"]),
    "TFT_Item_BrambleVest": ("Bramble Vest", ["TFT_Item_ChainVest", "TFT_Item_ChainVest"]),
    "TFT_Item_DragonsClaw": ("Dragon's Claw", ["TFT_Item_NegatronCloak", "TFT_Item_NegatronCloak"]),
    "TFT_Item_GiantSlayer": ("Giant Slayer", ["TFT_Item_BFSword", "TFT_Item_RecurveBow"]),
    "TFT19_Item_PentakillEmblemItem": ("Pentakill Emblem", ["TFT_Item_Spatula", "TFT_Item_BFSword"]),
}

AUGMENTS = {
    "TFT19_Augment_PentakillQuest": "Pentakill Quest",
    "TFT19_Augment_KDAQuest": "K/DA Quest",
    "TFT_Augment_CyberneticImplants": "Cybernetic Implants",
    "TFT_Augment_Ascension": "Ascension",
    "TFT_Augment_RichGetRicher": "Rich Get Richer",
}


def cdragon_json() -> dict:
    items = [
        {"apiName": api, "name": name, "composition": [], "icon": f"ASSETS/Maps/TFT/Icons/Items/{api}.tex"}
        for api, name in COMPONENTS.items()
    ]
    items += [
        {"apiName": api, "name": name, "composition": parts, "icon": f"ASSETS/Maps/TFT/Icons/Items/{api}.tex"}
        for api, (name, parts) in COMPLETED.items()
    ]
    items += [
        {"apiName": "TFT5_Item_InfinityEdgeRadiant", "name": "Radiant Infinity Edge", "composition": []},
        {"apiName": "TFT_Item_Artifact_Deathblade", "name": "Deathblade (Artifact)", "composition": []},
    ]
    items += [
        {"apiName": api, "name": name, "composition": [], "associatedTraits": [], "icon": None}
        for api, name in AUGMENTS.items()
    ]
    set19 = {
        "mutator": "TFTSet19",
        "name": "Prismatic Tour",
        "number": 19,
        "traits": [
            {
                "apiName": api,
                "name": name,
                "effects": [{"minUnits": b, "maxUnits": 25, "style": i + 1} for i, b in enumerate(bps)],
                "icon": f"ASSETS/UX/TraitIcons/{api}.TFT_Set19.tex",
            }
            for api, (name, bps) in TRAITS.items()
        ],
        "champions": [
            {
                "apiName": api,
                "characterName": api,
                "name": name,
                "cost": cost,
                "traits": traits,
                "squareIcon": f"ASSETS/Characters/{api}/HUD/{api}_Square.TFT_Set19.tex",
            }
            for api, (name, cost, traits) in CHAMPIONS.items()
        ]
        + [
            {"apiName": "TFT19_TrainingDummy", "name": "Training Dummy", "cost": 1, "traits": []},
            {"apiName": "TFT19_Summon_Wisp", "name": "Wisp", "cost": 8, "traits": ["Mystic"]},
        ],
    }
    old_set = {
        "mutator": "TFTSet18",
        "name": "Enchanted Wilds",
        "number": 18,
        "traits": [],
        "champions": [{"apiName": "TFT18_Old", "name": "Old", "cost": 1, "traits": []}],
    }
    revival = {"mutator": "TFTSet19_Revival", "name": "Revival", "number": 19, "traits": [], "champions": []}
    return {"items": items, "setData": [old_set, set19, revival], "sets": {}}


def planner_json(with_codes: bool = True) -> dict:
    entries = []
    for index, api in enumerate(sorted(CHAMPIONS), start=1):
        entry = {"character_id": api, "display_name": CHAMPIONS[api][0], "tier": CHAMPIONS[api][1]}
        if with_codes:
            entry["team_planner_code"] = index
        entries.append(entry)
    return {"TFTSet18": [], "TFTSet19": entries}


@pytest.fixture
def gamedata():
    return parse_gamedata(cdragon_json(), planner_json())


# -- synthetic matches -------------------------------------------------------
ARCHETYPES = {
    # name: (strength, units as (api, stars, items), augments pool)
    "pentakill": (
        2.0,
        [
            ("TFT19_Karthus", 2, ["TFT_Item_RabadonsDeathcap", "TFT_Item_JeweledGauntlet", "TFT_Item_BlueBuff"]),
            ("TFT19_Mordekaiser", 2, ["TFT_Item_WarmogsArmor", "TFT_Item_BrambleVest", "TFT_Item_DragonsClaw"]),
            ("TFT19_Yorick", 2, []),
            ("TFT19_Olaf", 2, []),
            ("TFT19_Kayle", 1, []),
            ("TFT19_Ahri", 1, []),
            ("TFT19_Jhin", 2, []),
            ("TFT19_Evelynn", 1, []),
        ],
        ["TFT19_Augment_PentakillQuest", "TFT_Augment_CyberneticImplants", "TFT_Augment_Ascension"],
    ),
    "kda": (
        4.0,
        [
            ("TFT19_Ahri", 2, ["TFT_Item_RabadonsDeathcap", "TFT_Item_JeweledGauntlet", "TFT_Item_BlueBuff"]),
            ("TFT19_Evelynn", 2, ["TFT_Item_WarmogsArmor", "TFT_Item_BrambleVest", "TFT_Item_DragonsClaw"]),
            ("TFT19_Kaisa", 2, []),
            ("TFT19_Akali", 2, []),
            ("TFT19_Seraphine", 1, []),
            ("TFT19_Karthus", 1, []),
            ("TFT19_Mordekaiser", 1, []),
            ("TFT19_Olaf", 1, []),
        ],
        ["TFT19_Augment_KDAQuest", "TFT_Augment_RichGetRicher", "TFT_Augment_Ascension"],
    ),
    "sniper": (
        6.0,
        [
            ("TFT19_Kaisa", 3, ["TFT_Item_InfinityEdge", "TFT_Item_GiantSlayer", "TFT_Item_GuinsoosRageblade"]),
            ("TFT19_Akali", 3, []),
            ("TFT19_Jhin", 3, ["TFT_Item_InfinityEdge"]),
            ("TFT19_Kayle", 1, []),
            ("TFT19_Yorick", 2, ["TFT_Item_WarmogsArmor", "TFT_Item_BrambleVest"]),
            ("TFT19_Olaf", 2, []),
            ("TFT19_Evelynn", 1, []),
        ],
        ["TFT_Augment_RichGetRicher", "TFT_Augment_CyberneticImplants", "TFT_Augment_Ascension"],
    ),
}


def traits_for(unit_ids: list[str]) -> list[dict]:
    by_name = {name: api for api, (name, _) in TRAITS.items()}
    counts: Counter[str] = Counter()
    for api in set(unit_ids):
        for trait_name in CHAMPIONS[api][2]:
            counts[by_name[trait_name]] += 1
    traits = []
    for api, n in counts.items():
        breakpoints = TRAITS[api][1]
        tier = sum(1 for b in breakpoints if n >= b)
        style = 3 if breakpoints == (1,) and tier else tier
        traits.append({"name": api, "num_units": n, "style": style, "tier_current": tier, "tier_total": len(breakpoints)})
    return traits


def make_participant(rng: random.Random, archetype: str, puuid: str) -> dict:
    _, units, augment_pool = ARCHETYPES[archetype]
    chosen = list(units)
    if rng.random() < 0.3:
        chosen = chosen[:-1]  # sometimes one unit short
    unit_payloads = [
        {"character_id": api, "itemNames": list(items), "name": "", "rarity": 0, "tier": stars}
        for api, stars, items in chosen
    ]
    if rng.random() < 0.2:
        unit_payloads.append({"character_id": "TFT19_TrainingDummy", "itemNames": [], "tier": 1})
    augments = rng.sample(augment_pool, 3)
    return {
        "puuid": puuid,
        "level": 9 if rng.random() < 0.2 else 8,
        "augments": augments,
        "traits": traits_for([api for api, _, _ in chosen]),
        "units": unit_payloads,
        "gold_left": 3,
        "last_round": 33,
    }


def make_match(match_id: str, participants: list[dict], *, queue_id: int = 1100, set_number: int = SET) -> dict:
    return {
        "metadata": {"data_version": "6", "match_id": match_id, "participants": [p["puuid"] for p in participants]},
        "info": {
            "game_datetime": 1765000000000,
            "game_length": 2100.0,
            "game_version": VERSION,
            "queue_id": queue_id,
            "tft_set_number": set_number,
            "tft_game_type": "standard",
            "participants": participants,
        },
    }


def synthetic_matches(n: int = 60, seed: int = 7, prefix: str = "EUW1_") -> list[dict]:
    """Matches of 8 players; Pentakill boards place best, Sniper boards worst."""
    rng = random.Random(seed)
    names = list(ARCHETYPES)
    matches = []
    for m in range(n):
        lobby = []
        for p in range(8):
            archetype = names[(m + p) % len(names)]
            participant = make_participant(rng, archetype, f"puuid-{m}-{p}")
            lobby.append((ARCHETYPES[archetype][0] + rng.gauss(0, 1.2), participant))
        lobby.sort(key=lambda pair: pair[0])
        participants = []
        for placement, (_, participant) in enumerate(lobby, start=1):
            participant["placement"] = placement
            participants.append(participant)
        matches.append(make_match(f"{prefix}{1000 + m}", participants))
    return matches


def synthetic_boards(n: int = 60, seed: int = 7) -> list[Board]:
    boards = []
    for match in synthetic_matches(n, seed):
        patch = patch_from_version(match["info"]["game_version"])
        match_id = match["metadata"]["match_id"]
        boards.extend(parse_participant(raw, match_id=match_id, patch=patch) for raw in match["info"]["participants"])
    return boards


# -- fake time and fake Riot API ---------------------------------------------
class FakeClock:
    """A monotonic clock that only moves when someone sleeps, so tests never wait."""

    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += max(seconds, 0.0)


def fake_riot_client(handler, api_key: str | None = "RGAPI-test") -> RiotClient:
    clock = FakeClock()
    return RiotClient(
        api_key,
        transport=httpx.MockTransport(handler),
        sleep=clock.sleep,
        limiter_factory=lambda: RateLimiter(clock=clock, sleep=clock.sleep),
    )


@pytest.fixture(autouse=True)
def no_real_credential_store(monkeypatch):
    """Tests never touch the Windows Credential Manager of the machine running them (it may hold
    the real key); a test that needs a store installs a fake one."""
    from autotft import keystore

    monkeypatch.setattr(keystore, "backend", lambda: None)


class FakeCredentials:
    def __init__(self):
        self.saved: dict[str, str] = {}

    def read(self, target):
        return self.saved.get(target)

    def write(self, target, secret):
        self.saved[target] = secret

    def delete(self, target):
        self.saved.pop(target, None)
