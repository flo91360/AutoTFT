# AutoTFT

A personal Teamfight Tactics coach. AutoTFT builds its own meta statistics from the
official Riot API, groups the final boards of high-elo ranked games into comps, and
shows a tier list and comp sheets on a local web page you keep open on a second screen.

Each comp sheet gives the core and flex units, the carry's items, the other item
holders, the components to hold early, a leveling plan, the augments that do best
with the comp, and a **Team Planner code** you copy and paste into the in-game
Team Planner (the game accepts it even mid-game).

AutoTFT follows Riot's rules for TFT tools: everything it shows is computed before
your games from public match data. It never reads the game client, never tracks
opponents and never acts in the game.

## Install (Windows)

1. Install [uv](https://docs.astral.sh/uv/) in PowerShell:
   `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
2. Download this repository (green **Code** button, then **Download ZIP**) and unzip it,
   or `git clone` it.
3. Create a file named `.env` in the AutoTFT folder with your Riot API key:
   ```
   RIOT_API_KEY=RGAPI-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
   ```
   Get the key at [developer.riotgames.com](https://developer.riotgames.com). The
   development key expires every 24 hours; register a personal product for a key that lasts.

## Use

From the AutoTFT folder:

```
uv run autotft update        # game data + recent ranked matches + stats
uv run autotft serve --open  # opens http://127.0.0.1:8765 in your browser
```

Drag the browser window to your second screen. Run `update` once a day or after a
patch; the first run takes the longest because of the API rate limit (about 100
requests every 2 minutes per region with a personal key).

Useful options for `update` and `crawl`:

| Option | Default | Meaning |
| --- | --- | --- |
| `--platforms` | `euw1,kr,na1` | Servers to collect from; each has its own rate limit |
| `--min-tier` | `DIAMOND` | Lowest ranked tier included |
| `--players` | `200` | Players per server, highest-ranked first |
| `--per-player` | `10` | Recent games per player |
| `--max-matches` | `1000` | New matches per server and per run |
| `--days` | `10` | Ignore games older than this |

Other commands: `autotft tierlist` prints the tier list, `autotft planner-code Ahri Jinx ...`
builds a Team Planner code, `autotft planner-code --decode <code>` reads one.

## How it works

1. **Game data** (`autotft gamedata`): champions, traits, items, augments and Team
   Planner indexes from [CommunityDragon](https://communitydragon.org). When
   CommunityDragon has not published a new set yet, AutoTFT uses Riot's
   [Data Dragon](https://developer.riotgames.com/docs/tft#static-data) instead: names,
   costs, items and augments come from there, and which champion has which trait (and
   trait breakpoints) is read back from match boards during `autotft stats`. Team
   Planner codes are not shown in that case, since only CommunityDragon has the indexes.
2. **Matches** (`autotft crawl`): Challenger to Diamond players from TFT-LEAGUE-V1, their
   recent ranked games from TFT-MATCH-V1, stored in `data/autotft.sqlite`.
3. **Stats** (`autotft stats`): the newest patch with enough games is kept; each final
   board is tagged with its main carry (most items) and main trait, frequent pairs become
   comps, and the rest join the closest comp. Averages are shrunk toward 4.5 so that
   small samples do not top the list. Results go to `data/stats.json`.
4. **Web app** (`autotft serve`): reads `stats.json` on every page load.

### Set 19 (Prismatic Tour) notes

- CommunityDragon had no Set 19 data at launch, so game data comes from Data Dragon (see above).
- Match payloads no longer carry a patch number (`game_version` is
  `TFT Unreal Version ?.?.?.?`) nor the augments players picked: matches are grouped as
  "Set 19" and the augment pages stay empty.

## Development

```
uv sync
uv run pytest
```

Settings can also come from environment variables: `AUTOTFT_DATA_DIR`,
`AUTOTFT_PLATFORMS`, `AUTOTFT_MIN_TIER`, `AUTOTFT_LOCALE`, `AUTOTFT_CDRAGON_CHANNEL`.
