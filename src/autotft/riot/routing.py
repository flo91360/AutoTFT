"""Riot API routing: platform hosts (league, summoner) and regional hosts (match)."""

from __future__ import annotations

PLATFORM_TO_REGION = {
    "euw1": "europe",
    "eun1": "europe",
    "tr1": "europe",
    "ru": "europe",
    "me1": "europe",
    "na1": "americas",
    "br1": "americas",
    "la1": "americas",
    "la2": "americas",
    "kr": "asia",
    "jp1": "asia",
    "oc1": "sea",
    "sg2": "sea",
    "tw2": "sea",
    "vn2": "sea",
}


def region_for(platform: str) -> str:
    try:
        return PLATFORM_TO_REGION[platform.lower()]
    except KeyError as exc:
        known = ", ".join(sorted(PLATFORM_TO_REGION))
        raise ValueError(f"Unknown platform {platform!r}; expected one of {known}") from exc


def platform_host(platform: str) -> str:
    region_for(platform)  # validates the name
    return f"{platform.lower()}.api.riotgames.com"


def region_host(region: str) -> str:
    return f"{region.lower()}.api.riotgames.com"
