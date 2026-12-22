"""Runtime settings, read from environment variables and an optional ``.env`` file."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from autotft import keystore
from autotft.files import write_text

DEFAULT_PLATFORMS = ("euw1", "eun1", "kr", "na1")  # EUW and EUNE share Europe's budget
APEX_TIERS = ("CHALLENGER", "GRANDMASTER", "MASTER")
DIVISION_TIERS = ("DIAMOND", "EMERALD", "PLATINUM", "GOLD", "SILVER", "BRONZE", "IRON")
TIER_ORDER = APEX_TIERS + DIVISION_TIERS
RANKED_TFT_QUEUE_ID = 1100
DOUBLE_UP_QUEUE_ID = 1160
# The game modes AutoTFT follows. Each has its own games, stats and My games report: Double Up
# boards never enter the solo stats, and the other way round.
SOLO, DOUBLE_UP = "solo", "doubleup"
MODES = {SOLO: RANKED_TFT_QUEUE_ID, DOUBLE_UP: DOUBLE_UP_QUEUE_ID}
MODE_LABELS = {SOLO: "Ranked", DOUBLE_UP: "Double Up"}
# The league entry of each mode in TFT-LEAGUE-V1 answers.
LEAGUE_QUEUES = {SOLO: "RANKED_TFT", DOUBLE_UP: "RANKED_TFT_DOUBLE_UP"}
KEPT_QUEUES = tuple(MODES.values())
# The settings a backup carries, by their name in the settings file: your choices, never the Riot API
# key, the phone's secret link, or what belongs to this computer.
KEPT_SETTINGS = (
    "AUTOTFT_RIOT_ID", "AUTOTFT_MY_PLATFORM", "AUTOTFT_COACH_TIER", "AUTOTFT_STATS_REGION",
    "AUTOTFT_REFERENCE_PLAYERS", "AUTOTFT_PLATFORMS", "AUTOTFT_MIN_TIER", "AUTOTFT_LOCALE",
    "AUTOTFT_GAME_LOCALE", "AUTOTFT_CDRAGON_CHANNEL",
)


def load_dotenv(path: Path) -> dict[str, str]:
    """Parse a minimal ``KEY=value`` file. Lines starting with ``#`` are ignored."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def save_api_key(settings: "Settings", key: str | None) -> dict[str, str | None]:
    """Where a new key goes: the Windows Credential Manager when the app uses it (the file then
    keeps no key), else the settings file. Returns the file updates to make."""
    if key and settings.key_in_store and keystore.write_key(key):
        return {"RIOT_API_KEY": None, keystore.MARKER: keystore.WINDOWS}
    return {"RIOT_API_KEY": key}


def move_key_to_store(path: Path) -> bool:
    """AutoTFT.exe at launch: a key kept in plain text in settings.env moves to the Windows
    Credential Manager, and the file only keeps the marker. Nothing changes if Windows cannot
    store it or read it back. Returns whether the file changed."""
    if not keystore.available():
        return False
    values = load_dotenv(path)
    key = values.get("RIOT_API_KEY")
    if values.get(keystore.MARKER) == keystore.WINDOWS and not key:
        return False
    if key and not keystore.write_key(key):
        return False
    save_dotenv(path, {"RIOT_API_KEY": None, keystore.MARKER: keystore.WINDOWS})
    return True


def save_dotenv(path: Path, updates: dict[str, str | None]) -> None:
    """Set (or remove, with ``None``) keys in a ``KEY=value`` file, keeping its other lines."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    pending = dict(updates)
    out: list[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in pending:
            value = pending.pop(key)
            if value is not None:
                out.append(f"{key}={value}")
            continue
        out.append(line)
    out.extend(f"{key}={value}" for key, value in pending.items() if value is not None)
    write_text(path, "\n".join(out) + "\n")


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path("data"))
    # Optional: in a cloud session the key can be injected by a network proxy instead.
    api_key: str | None = None
    platforms: tuple[str, ...] = DEFAULT_PLATFORMS
    # Lowest rank whose games are collected; the pages' elo menu goes from Challenger down to it.
    min_tier: str = "GOLD"
    locale: str = "en_us"
    # Language of the game client: the augments guide shows and searches augment names in it too.
    game_locale: str = "fr_fr"
    cdragon_channel: str = "latest"
    # Your own account, for the "My games" page: Name#TAG and the platform it plays on.
    riot_id: str | None = None
    my_platform: str = "euw1"
    # The rank your games are measured against: this tier and above (Master for Master+).
    coach_tier: str = "DIAMOND"
    # The region the stats read: "auto" (your server's) once it has enough games, "all", or one
    # routing region (europe, americas, asia, sea).
    stats_region: str = "auto"
    # Players you learn from (C4): Riot IDs, their last finished games on the References page.
    reference_players: tuple[str, ...] = ()
    # The settings file this came from; the Settings page writes to it.
    env_file: Path | None = None
    lan_access: bool = False  # open from a phone on the same Wi-Fi, behind lan_token (see autotft.lan)
    lan_token: str | None = None
    key_in_store: bool = False  # the key lives in the Windows Credential Manager (see autotft.keystore)
    mode: str = SOLO  # the game mode whose stats and report the paths below point to

    def for_mode(self, mode: str) -> "Settings":
        """The same settings, pointed at another mode's stats and My games report."""
        return replace(self, mode=mode if mode in MODES else SOLO)

    def reread(self) -> None:
        """Take the choices of KEPT_SETTINGS from the settings file as it is now."""
        fresh = Settings.from_env(self.env_file)
        for name in KEPT_SETTINGS:
            attribute = name.removeprefix("AUTOTFT_").lower()
            setattr(self, attribute, getattr(fresh, attribute))

    @property
    def queue_id(self) -> int:
        return MODES.get(self.mode, RANKED_TFT_QUEUE_ID)

    @property
    def mode_dir(self) -> Path:
        """Where a mode's own files live: the data folder for ranked, ``doubleup/`` in it for Double Up."""
        return self.data_dir if self.mode == SOLO else self.data_dir / self.mode

    @property
    def db_path(self) -> Path:
        return self.data_dir / "autotft.sqlite"

    @property
    def gamedata_path(self) -> Path:
        return self.data_dir / "gamedata.json"

    @property
    def stats_path(self) -> Path:
        """Stats of the default elo band (Diamond+ when it has enough games), of this mode."""
        return self.mode_dir / "stats.json"

    def band_stats_path(self, tier: str) -> Path:
        """Stats of another elo band: ``stats-master.json`` holds the Master+ games."""
        return self.mode_dir / f"stats-{tier.lower()}.json"

    @property
    def status_path(self) -> Path:
        return self.data_dir / "status.json"

    @property
    def my_matches_path(self) -> Path:
        return self.data_dir / "my_matches.json"

    @property
    def references_path(self) -> Path:
        return self.data_dir / "references.json"

    @property
    def journal_path(self) -> Path:
        """Your notes on your own games, after each one: augments, opener, streak, pivot."""
        return self.data_dir / "journal.json"

    @property
    def api_usage_path(self) -> Path:
        """Riot API requests per day, rate-limit answers and errors, for the Data page."""
        return self.data_dir / "api_usage.json"

    @property
    def unlocks_path(self) -> Path:
        """The quests that unlock the locked champions, read from Data Dragon."""
        return self.data_dir / "unlocks.json"

    @property
    def sources_path(self) -> Path:
        """The daily check of Data Dragon, CommunityDragon and MetaTFT."""
        return self.data_dir / "sources.json"

    @property
    def patch_path(self) -> Path:
        """The patch being played and its start, as MetaTFT last gave them."""
        return self.data_dir / "patch.json"

    @property
    def quiz_path(self) -> Path:
        """Your answers to the meta quiz, for spaced repetition."""
        return self.data_dir / "quiz.json"

    @property
    def openings_path(self) -> Path:
        """Your answers to the opening trainer, in this mode: its comps are the mode's."""
        return self.mode_dir / "openings.json"

    @property
    def favorites_path(self) -> Path:
        """The comps you starred: the tier list shows them first."""
        return self.data_dir / "favorites.json"

    @property
    def me_path(self) -> Path:
        """The My games report of this mode. The games themselves (``my_matches.json``) are shared."""
        return self.mode_dir / "me.json"

    @property
    def augment_stats_path(self) -> Path:
        """Augment win rates from outside Riot's match data: the Augments page's tier list."""
        return self.data_dir / "augment_stats.json"

    @classmethod
    def from_env(cls, env_file: Path | None = Path(".env")) -> "Settings":
        file_values = load_dotenv(env_file) if env_file else {}

        def get(name: str) -> str | None:
            return os.environ.get(name) or file_values.get(name) or None

        settings = cls()
        settings.env_file = env_file
        if data_dir := get("AUTOTFT_DATA_DIR"):
            settings.data_dir = Path(data_dir)
        settings.api_key = get("RIOT_API_KEY")
        if file_values.get(keystore.MARKER) == keystore.WINDOWS:
            settings.key_in_store = True
            settings.api_key = os.environ.get("RIOT_API_KEY") or keystore.read_key() or settings.api_key
        if platforms := get("AUTOTFT_PLATFORMS"):
            settings.platforms = tuple(p.strip().lower() for p in platforms.split(",") if p.strip())
        if min_tier := get("AUTOTFT_MIN_TIER"):
            settings.min_tier = min_tier.strip().upper()
        if locale := get("AUTOTFT_LOCALE"):
            settings.locale = locale.strip().lower()
        if game_locale := get("AUTOTFT_GAME_LOCALE"):
            settings.game_locale = game_locale.strip().lower()
        if channel := get("AUTOTFT_CDRAGON_CHANNEL"):
            settings.cdragon_channel = channel.strip()
        if riot_id := get("AUTOTFT_RIOT_ID"):
            settings.riot_id = riot_id.strip()
        if my_platform := get("AUTOTFT_MY_PLATFORM"):
            settings.my_platform = my_platform.strip().lower()
        if stats_region := (get("AUTOTFT_STATS_REGION") or "").strip().lower():
            settings.stats_region = stats_region
        if refs := get("AUTOTFT_REFERENCE_PLAYERS"):
            settings.reference_players = parse_reference_players(refs)
        if (coach_tier := (get("AUTOTFT_COACH_TIER") or "").strip().upper()) in TIER_ORDER:
            settings.coach_tier = coach_tier
        settings.lan_access = (get("AUTOTFT_LAN_ACCESS") or "").strip() == "1"
        settings.lan_token = get("AUTOTFT_LAN_TOKEN")
        return settings


MAX_REFERENCE_PLAYERS = 5


def parse_reference_players(text: str) -> tuple[str, ...]:
    """``"A#EUW, B#1234"`` -> ``("A#EUW", "B#1234")``: Riot IDs only, at most 5, no duplicates."""
    out: list[str] = []
    for part in text.replace(";", ",").split(","):
        name = part.strip()
        if "#" in name and name.casefold() not in {o.casefold() for o in out}:
            out.append(name)
    return tuple(out[:MAX_REFERENCE_PLAYERS])


def tiers_at_or_above(min_tier: str) -> tuple[str, ...]:
    """Ranked tiers from Challenger down to ``min_tier`` included."""
    min_tier = min_tier.upper()
    if min_tier not in TIER_ORDER:
        raise ValueError(f"Unknown tier {min_tier!r}; expected one of {', '.join(TIER_ORDER)}")
    return TIER_ORDER[: TIER_ORDER.index(min_tier) + 1]
