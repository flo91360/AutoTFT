# AutoTFT

A personal Teamfight Tactics coach. AutoTFT builds its own meta statistics from the
official Riot API, groups the final boards of ranked games into comps, and
shows a tier list and comp sheets on a local web page you keep open on a second screen.

The menu has four entries, on a phone too: **Comps** (tier list, second screen, compare),
**Guides** (early game, early picks, items, augments, basics), **Train** (opening trainer, quiz,
revision) and **My games**. The pages of the current entry are on the line below it.

The **Games** list at the top of every page picks the rank of the games behind the stats:
Challenger, Grandmaster+, Master+, Diamond+ (the default), Emerald+, Platinum+ or Gold+.
"Master+" keeps the games played at Master, Grandmaster and Challenger. AutoTFT remembers
the choice. A rank with fewer than 100 games, or with no games of its own yet, is listed
but greyed out.

The **Ranked / Double Up** switch next to it picks the game mode. Each browser tab keeps its own
(every link carries it: `?mode=doubleup`), so you can read both side by side; AutoTFT opens on
the last one you used.
The two modes never mix: Double Up games (queue 1160) are stored with their queue, and make
their own tier list, comp sheets, items, early game, stats and **My games** report, in the
`doubleup/` folder of the data folder; ranked games (queue 1100) make the ranked ones. Each
update collects both: the ranked ladder's players as before, plus players of the Double Up
ladder (Diamond and up, their Double Up rank is not stored: elo bands always read ranked tiers).
On the Double Up tier list and comp sheets an average uses Riot's place for the player, 1 to 8:
places 1 and 2 are the first team, and both count as a win.
The Double Up pages fill in after the first update that finds Double Up games. Each Double Up
comp sheet adds **With your partner**: the team's place (1 to 4) when the comp is played, and
the partner comps that surely beat the average team with it, from the teams of finished Double
Up games (`partner_group_id`). A pair needs 10 teams, and its likely place starts from the
strength of its two comps: with hundreds of pairs and a dozen teams on each, the best plain
averages are luck (2.0 on the games that picked them, 2.5 on the others).

In Double Up, **My games** and the coach count your **team's place**, 1 to 4: both partners go out
at the same round, and nothing in their boards tells the first of the two from the second. Each game sheet
puts your final board and your partner's side by side, with what the boards out at the same round
are worth, and the lobby reads team by team. **With your partner**, on My games, sums up the games
you played with your usual partner (3 or more): whose board is usually the smaller, whose was short
in the games that went wrong, what they end on, and the pairs of comps you played twice. Measured on
3,664 teams: both boards count the same for the team's place, and fielding the same champions as your
partner costs nothing (2.50 on average with none in common, 2.51 with three).

The tier list opens with the **10 comps to learn first**, then shows each comp's average
placement with its **95% margin of error**, its units with their usual star level and its
**key units** (the carry and the main item holders, at least three) with their star level
and the three items built most often on them. **A comp is a team**: the same champions make
one line whoever ends the game with the most items, and **Ends on** lists those final carries
with their share of the games (the comp sheet adds each one's place, level and share of the
top 4s). The **Hide comps with a 5-cost carry** button
hides the comps that depend on hitting a 5-cost unit, on the tier list, the Items page and the Early
game page; AutoTFT remembers the choice. Each comp sheet adds the core and flex units, the
carry's full item table, the components to hold early, a leveling plan, the trait augments
of the comp with their tier, and a **Team Planner code** you copy and paste into the
in-game Team Planner (the game accepts it even mid-game).

Every comp also names the **early item holder**: the cheap champion that should hold the main
carry's items until you find the carry, so the items win rounds in stages 2 and 3. It is picked
from the finished games (a cheap unit seen with the same kind of items as the carry, not
tank items), the synergies it shares with the carry and the comp, and how often it stays on the
final board. The tier list shows it on each card, the comp sheet explains why, and the Early game
page adds it to the comps each board leads to. A 1 or 2-cost carry simply holds its own items.

The **Augments** page is a **tier list of the augments**, whatever the comp, from S (the best
augments) to D (avoid them). Each tile gives the augment's icon, framed by its rarity (silver,
gold, prismatic), and its name as the game shows it (French by default, see
`AUTOTFT_GAME_LOCALE`) with the English one under it; hovering it shows its text in either
language, the picks it is offered at and its kind (economy, items, combat...). It is a table to
learn before your games: the search takes several names, commas between them, in French or in
English, accents optional, to compare them. Tabs (2-1, 3-2, 4-2) keep the augments the game
offers at that pick.

The tiers are [MetaTFT](https://www.metatft.com/augments)'s augment tier list, kept by its
esports team. Riot's match data stopped saying which augments players take in Set 13, and
MetaTFT no longer publishes augment win rates, only this list. AutoTFT reads it at each
update, and when the app starts with a copy over 12 hours old. MetaTFT has no public API:
AutoTFT reads the addresses its own pages read (`api-hc.metatft.com` for the tier list,
`data.metatft.com` for each augment's rarity, picks, names and text), for personal use, and
the list stays MetaTFT's work. If they change, the update goes on and the last copy stays.
The copy is `augment_stats.json` in the data folder:

```json
{"source": "MetaTFT", "url": "https://www.metatft.com/augments", "kind": "tier list",
 "by": "MetaTFT's esports team", "set": "TFTSet19", "updated_at": "2026-12-09T01:32:13.205Z",
 "fetched_at": "2026-12-09T15:48:01+00:00",
 "augments": [{"id": "DA_CalculatedLoss", "tier": "S", "name": "Calculated Loss",
               "local_name": "Défaite planifiée", "rarity": "Gold", "tags": ["econ"], "rounds": ["2-1"],
               "description": "After losing your combat, gain 2 gold and a free Shop reroll."}]}
```

Only `augments`, each with a Data Dragon id or a name and a `tier`, is required; the names
and texts fill in the augments Data Dragon does not list yet. A list kept for another set is
not shown. The file may also hold numbers instead of tiers (each augment's `avg_placement`
and `games`, optionally `top4_rate`, `win_rate` and `by_stage` for each pick): the page then
gives the tiers itself, from the average place against the average augment's (a third of a
place better or more is S, within a tenth of a place is B), lists augments under 30 games
apart, and pulls a small sample toward the average first. Without the file, the page lists
every augment of the set with its text, without tiers. Each comp sheet shows the tier of the
trait augments of the traits it plays, and links each kind of augment its game plan likes
(Economy, Levels, Rerolls...) to the tier list, filtered. A tier list is static data,
published before any game, which Riot's TFT policy allows.

**Hero augments**, the ones that turn a cheap champion into a carry ("Your strongest Sett
becomes an Attack Fighter..."), are also measured from AutoTFT's own games: Riot's match data
does not list augments, but these champions only hold damage items when they carry, so the
final boards where the champion holds at least two damage items (Thief's Gloves left out, its
items are random) are almost always games with the augment. Their cards, under the tier list,
give the augment's average place with margin and tier, the items that go on the hero, the
board and traits around it, and the closest comps of the tier list. A comp sheet whose comp
often hosts a hero augment says so at the top. Augment win rates are static data, available
before the game, which Riot's TFT policy allows: nothing reads a game in progress.

Every page reads the same way, so the useful part shows at a glance: each champion is a portrait
framed in its cost color with its usual stars, the main carry has a gold frame, item icons sit
under the units that hold them, and each average placement comes with its margin of error on a
3-to-6 bar (green up to 4.4, the cut of an A). The tier list has one line per comp and a search box (press `/`)
for a champion, a trait or a comp. The badge at the top right tells how fresh the data is and
leads to the Settings.

Part of each set's champions start every game locked: a quest in the game adds them to the shop.
AutoTFT marks them with a padlock, and a comp that needs some opens on an **ATTENTION** reminder
listing the champions to unlock (its carry, its early item holder, the rest of its final board)
and what to do for each. The Early game boards around 2-1 do without them; a later board may add
one, after the boards as strong without it, and says what unlocks it. Since Set 19, Data Dragon
publishes these quests (`tft-unlockable.json`): each update reads them, in English and in the
game client's language, and compares them with the table kept by hand (`gamedata/unlocks.py`).
The hand wording stays while the numbers and the level agree; a quest a patch changed takes
Riot's text, and the update log lists every difference. Without that file the hand table is used.

AutoTFT follows Riot's rules for TFT tools: everything it shows is computed before
your games from public match data. It never reads the game client, never tracks
opponents and never acts in the game.

## Download (Windows)

1. Download **[AutoTFT.exe](https://github.com/flo91360/AutoTFT/releases/latest/download/AutoTFT.exe)**.
   Nothing else to install: no Python, no uv, no Git.
2. Double-click it. The first time, Windows SmartScreen may say it protected your PC
   (the app is not signed): click **More info**, then **Run anyway**.
3. AutoTFT opens in your browser on its **Settings** page. Paste your Riot API key (from
   [developer.riotgames.com](https://developer.riotgames.com)) and, if you like, your Riot ID for
   the My games page, then **Save**. The first update starts at once; with a development key
   it can take up to an hour.

Keep AutoTFT running while you play: its gold icon in the notification area (next to the
clock) opens the page, hides or shows the black window, and quits. On the Settings page,
**Start AutoTFT with Windows** starts it hidden at each session (`AutoTFT.exe --background`),
so the meta and your games stay up to date without opening it; it then installs a new version
without asking. Settings and data live in
`%LOCALAPPDATA%\AutoTFT`, so a new AutoTFT.exe keeps them. The API key is not in that folder:
AutoTFT.exe keeps it in the Windows Credential Manager ("AutoTFT/RiotApiKey"), encrypted with
your Windows login, and moves there a key an older version saved in `settings.env`.

At each launch, AutoTFT.exe asks GitHub whether a newer AutoTFT.exe was published (each change
merged into `main` publishes one, once all the tests pass). If so, the black window asks
`Update now? [Y/n]`: press Enter to download it, replace the exe in place and restart, or type `n`
to start the current version. Settings, the API key and the data are kept. Before installing,
AutoTFT backs everything up (see below; if that fails, the update waits for the next launch) and
starts the new exe once on an empty folder: one that does not run on your computer is not
installed. Without internet, AutoTFT just starts as it is.
`AutoTFT.exe --no-update` (or `AUTOTFT_NO_UPDATE=1`) skips the check.
A development key expires every 24 hours: paste the new one on the Settings page.

**The version you used before stays on your computer**: Settings, **About**, **Go back to build ...**
restarts AutoTFT with it, and only the next version is offered from then on. A page that fails has the same
button. The last five builds are also on the [releases page](https://github.com/flo91360/AutoTFT/releases).

**Backups** (Settings) are in `data\backups\`. Once a day AutoTFT copies what only you have: games
and LP, journal, quiz, openings, starred comps and settings, never the API key nor the phone link.
Before each new version it copies the database of collected games too, and checks the copy. The last 14 and
the last 5 are kept. **Restore** brings one back, after a copy of what you have now, so it can be
undone; games and LP read since the backup stay.

## Install from source (Windows)

1. Install [uv](https://docs.astral.sh/uv/) in PowerShell:
   `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
2. Download this repository (green **Code** button, then **Download ZIP**) and unzip it,
   or `git clone` it.
3. Create a file named `.env` in the AutoTFT folder with your Riot API key:
   ```
   RIOT_API_KEY=RGAPI-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
   ```
   Get the key at [developer.riotgames.com](https://developer.riotgames.com). The
   development key expires every 24 hours, which stops the automatic updates until you
   paste a new one: register a **personal product** there for a key that does not expire.

## Use

From the AutoTFT folder:

```
uv run autotft serve --open  # opens http://127.0.0.1:8765 and keeps the data fresh
```

Drag the browser window to your second screen and leave it open. While it runs,
AutoTFT updates itself in the background: right away if the data is older than an hour,
then every hour (`--update-every 3` for every 3 hours, `--update-every 0` to turn it
off). Each run starts with the players whose games it read longest ago, so the sample keeps
growing instead of reading the top of each ladder again, and once My games knows your rank,
your tier and the ones next to it get more players (and a tier below `AUTOTFT_MIN_TIER` is
added if that is where you play). The **Update now** button in the top bar starts one at once, for example right
after a patch. A failed update (an expired API key, say) shows a red banner; AutoTFT
reads `.env` again at each update, so a new key works without a restart.

`uv run autotft update` runs the same update by hand. The first one takes the longest
because of the API rate limit (about 100 requests every 2 minutes per region).

Useful options for `update` and `crawl`:

| Option | Default | Meaning |
| --- | --- | --- |
| `--platforms` | `euw1,eun1,kr,na1` | Servers to collect from; each region has its own rate limit, and EUW and EUNE share Europe's (EUNE gets a third) |
| `--min-tier` | `GOLD` | Lowest ranked tier whose games are collected (and the last entry of the Games list) |
| `--players` | `200` | Players per server, shared equally between Master+ and each tier below |
| `--per-player` | `10` | Recent games per player |
| `--max-matches` | `1000` | New matches per server and per run |
| `--days` | `10` | Ignore games older than this |
| `--all-patches` | off | Also fetch games from before the current patch |

**Compare** on a comp sheet puts two comps side by side (place, risk, levels, builds, board and
the units they share). Each comp also shows how it does in Master+ lobbies against lower ones,
and My games shows the average rank of each game's lobby (the other players' rank, read after
the game) and your results in stronger against weaker lobbies.

**Basics** puts the economy and levels in one place: interest, the level the field reaches by
stage (measured on finished games) and the level plans with their comps. The **meta quiz**
(`/quiz`) asks a few questions a day on the patch (a carry's items, the early holder, a comp's
tier and level plan) and brings each one back in 1, 3, 7 then 14 days.

To read AutoTFT on your phone, tick **Open AutoTFT from my phone** in Settings and restart it:
it then listens on your local network too, and a phone opens the secret link shown in Settings
once. Without that link another device gets nothing, and Settings never open from it. AutoTFT only
answers to an address (`127.0.0.1`, `192.168.1.10`) or `localhost`: a web site that makes its own
name lead to your computer is refused.

The tier list filters comps by style (reroll, fast 8, fast 9) and shows the comps you star
first. **Second screen** (`/focus`) keeps one comp on one screen, a second one or a phone: its
boards from level 4 to the last one, each key unit's items, its Team Planner code, and two comps
to move to when it does not come together, one that keeps its items and one that keeps its
champions. They come from the tier list and are the same in every game: a static reference, on
the comp sheet too. Each mode remembers its own comp.

Champion, trait, item and comp names follow the game client's language on every page
(`AUTOTFT_GAME_LOCALE`, French by default) while the interface stays in English; tooltips keep
the English name, and a search finds both. The **Data and
quota** page (the status chip in the top bar) shows the Riot API requests per day, the
rate-limit answers by type and the games collected per day, rank and region. AutoTFT.exe also
shows a Windows notification when a game is analysed, a patch arrives or the first tier list
of a patch is ready.

Other commands: `autotft tierlist` prints the tier list, `autotft planner-code Ahri Jinx ...`
builds a Team Planner code, `autotft planner-code --decode <code>` reads one, and
`autotft fields` lists the fields Riot's match payloads carry in the stored games.

### Early game

Each comp sheet opens with **Early game, level by level**, like the openers of comp sites: one
board per level (4 at 2-1, 5 at 2-5, 6 at 3-2, 7 at 3-5) that leads to the comp, chosen together so
each level keeps most of the one before. The boards mix the synergies of cheap champions with the
comp's own units (ringed in green: they stay), and the items sit under the unit that holds them
early: the carry's items on the comp's early holder (the one the game plan names), the next
unit's items (often the tank's) on the cheap champion whose usual items match them best. Locked
champions wait: none around 2-1, then one more per level. The Early game page opens on a "By comp"
tab with the level-4 board of every good comp.

The **Early game** page also shows how to combine 1 and 2-cost champions (and a 3-cost from an orb or
a box) into strong stage 2 and 3 boards: the best boards of 4, 5 and 6 units by the synergies they
activate, the units that can stand in for each other, the meta comps each board leads to, a
synergy map of every cheap champion and the traits that are easiest to activate early, one tab
each. Riot's
data only has final boards, so these boards are ranked by their synergies, not by measured win
rates. When the game data has no traits (Data Dragon), they are read from the collected games.

### Early picks

The **Early picks** page lists the 1, 2 and 3-cost champions. Tick the ones you like to open
with (a 1 or 2-cost you can get to 2 stars, a 3-cost from a box or an orb) and it shows the final
comps they lead to, with each comp's tier: first the comps where a pick holds the carry items
early or is the carry, then those where it stays on the final board. It is a lookup in the same
tier list, by champion, to prepare your openers before the game.

### Opening trainer

**Opening trainer** (`/openings`) trains the choice that starts every game. It makes up an
opening as you may have it at 2-1 (five champions from the shop at level 3, four components,
three augments of one rarity) and gives four comps to choose from; the answer shows the three
comps that fit best and why: the usual items those components already make, the champions of
each comp's first boards and what they do there, an augment for its traits or its plan, then its
average place. Every comp of the tier list takes its turn, an opening is only asked when one
comp clearly stands out, and a missed one comes back 1, 3 and 7 days later. Riot's data only has
final boards, so nobody can measure what an opening is worth: it is a rule of thumb. It is made
to train between games, and never reads one.

After a finished game, its sheet takes the opening you had (in **Your notes on this game**) and
shows the same reading next to the comp you played.

### Items guide

The **Items** page lists, for each component, the comps that need it and the items the meta
builds out of it, and for each item its best carriers: comp tier first, then the average place of
that carrier holding it (two tabs, with a search by item, component or champion). It is the same
static reference for everyone, built from finished games.

### My games

Add your Riot ID to `.env` (`AUTOTFT_RIOT_ID=Name#TAG`, plus `AUTOTFT_MY_PLATFORM=euw1` if you
play elsewhere) and run `autotft me`. The **My games** page then compares your last 30 ranked games
of the set with the meta: the comp each board matches, your average on it against the Diamond+
players, and your final level against theirs at the same place. The page opens with your results
(your team's in Double Up), your last games and the one thing to change in the next one. Below,
one line each: every tip of the coach, the week's plan, each game, your comps, your progress... A
line opens on a click and stays open the next time. `autotft update` refreshes
it too. It only reads games that are over. The coach compares you with Diamond+ players by
default; pick the rank you aim for (Master+, say) on the Settings page or with
`AUTOTFT_COACH_TIER=MASTER`. Until AutoTFT has 100 games of that rank, it compares with Diamond+,
then with every game it has (Double Up, mostly).

The coach's tips are few on purpose. Each habit (gold left when you go out, three finished items
on your carry, components left over, 2-star 4 and 5-costs, items, level...) is compared at the
same place, and a tip shows only when **fewer than 1 in 10 of these players** would get it: the
stats hold many games of the same players, so AutoTFT reads each of them exactly like you and
sets the bar from them. Any tip that turns out to be common among them is silenced. The tips come
in the order of how much each habit goes with the place, measured on 190 players: the gold left
first, then the carry's three items and the components left over. There is no tip about which
items the carry holds: 1st and 8th places hold as many of the meta's top 3 (1.4 on average).
"Mastered", on a comp, takes 10 games.

The sheet of a game compares your final board with the comp's usual one, or, when the board matches
no meta comp, names the closest comp and what was missing. It also has a short journal to fill in
after the game (your 3 augments, opener, streak, pivot): My games turns the notes into your own
stats by augment and opener. Your own files (journal, quiz answers, starred comps, games and LP)
are written in one piece, and each keeps its previous version beside it (`journal.json.bak`),
read if the file itself ever breaks. The **Revision** page puts your trusted comps on one printable page,
with the patch review below. To learn from
a few players you choose, list their Riot IDs in Settings (or
`AUTOTFT_REFERENCE_PLAYERS=Name#TAG,Other#TAG`): the **References** page shows the final boards
of their last finished games, and `autotft refs` fetches them by hand.

AutoTFT keeps every game it has fetched, so the comp table and the game list cover the whole
set, while the key numbers and the coach read your last 30 games. It also reads your rank and
shows the LP each game won or lost. While `autotft serve` (or AutoTFT.exe) runs, it looks for a
finished game every 3 minutes (one request when there is none; `--watch-every 0` turns it off)
and analyses it at once. The **Refresh my games** button at the top of My games does it right away,
after a game, without waiting for the next check (and works with the watcher off): it reads
your finished games in the background, then reloads the page.

## How it works

1. **Game data** (`autotft gamedata`): Riot's
   [Data Dragon](https://developer.riotgames.com/docs/tft#static-data) follows the TFT
   patch schedule and tells which set is live: names, costs, items and augments (their
   names and texts also in the game client's language, for the Augments page).
   [CommunityDragon](https://communitydragon.org) adds traits, breakpoints, item recipes
   and Team Planner indexes when it has the set. When it does not (Set 19 so far, as TFT
   now runs on its own Unreal client), champion traits and trait breakpoints are read back
   from match boards during `autotft stats`, and Team Planner indexes come from MetaTFT's
   set lookup. Once a day the update also checks that Data Dragon, CommunityDragon and
   MetaTFT answer in the format AutoTFT reads (`data/sources.json`): a source that broke
   shows in a banner and on the Data page, while the last good data stays in use.
2. **Patches**: since Set 19 matches carry no patch number, so AutoTFT dates them itself.
   Each update reads the live patch and its exact start in the small file MetaTFT's own pages
   use, small patches between two big ones included ("19.2b"): games are dated against it,
   even those played while this computer was off, and later updates only collect games of that
   patch. When the file cannot be read, or when its count of games stands still for two days,
   AutoTFT guesses: a change of the Data Dragon content or a new number in Riot's version list
   starts a patch at that moment, and when several champions do far better or worse from one
   day on, a banner offers to start a new patch from that day (Settings has a button to start
   one now). A patch started by hand can be undone in one click, and the exact patch replaces
   the guesses as soon as MetaTFT answers again.
3. **Matches** (`autotft crawl`): players from TFT-LEAGUE-V1, from Challenger down to
   `--min-tier` (Gold by default), and their recent ranked games from TFT-MATCH-V1, stored
   in `data/autotft.sqlite`. Master and above count as one group (best LP first), each tier
   below as another (its four divisions in turn); the groups share the players equally and
   take turns, so every rank gets its games even when `--max-matches` cuts the run short.
   Riot's match data has no rank: a game's rank is the middle rank of the collected players
   who played in it (the lower one when two are in the middle), as matchmaking puts
   players of the same level together. A game is ranked with the tiers its players had when it
   was played (each rank read is kept with its date). The meta pages read your server's
   region alone once it has 300 games (Settings › Meta from, or `AUTOTFT_STATS_REGION`), and
   boards of players who were not playing (almost no unit, level 5 or lower) are left out. After each crawl AutoTFT reads, from TFT-LEAGUE-V1,
   the rank of other players in the stored games (300 per platform and run, newest games
   first) until each game has four ranks known. How each player's game ended (round, gold
   left, damage, players eliminated, level, game length) is kept in a table of its own. Raw match payloads (about 13 KB a game) are kept only
   for the patches the stats read, the one before, and your own games; older games keep
   their boards and end-of-game fields, so the database stays small.
4. **Stats** (`autotft stats`): skipped when no game, rank or setting changed since the
   last run (`--force` recomputes anyway); champion traits read from games are kept for the
   patch until the boards grow by a quarter. The newest patch is used alone once it has 300 games;
   before that the previous patch fills in, and the page says so. Each final board is
   tagged with its main carry (most damage items) and main trait, frequent pairs become groups,
   groups with half their champions or more in common become one comp, whatever their carry
   (a small group joins the team it resembles most), and the other boards join the closest
   comp. Splitting a team by its final carry would make the line of its late 5-cost carry look
   strong and the line of its early carry look weak, when both are the same plan: only the long
   games find the 5-cost. 7-cost units never count
   as a carry or in the matching: they land on the boards of whoever survives, so they show
   the win rather than cause it. Averages are shrunk toward 4.5, the more so with few games,
   and come with a 95% margin of error. The letters are cut on the real spread of a set's
   comps, most of them between 4.0 and 5.0: S is 4.25 or better, A 4.4 or better, both proven
   better than average (9 chances in 10); C is worse than 4.6, D worse than 4.8 and proven worse
   than average; B is close to 4.5, or not proven yet. The leveling plan compares each comp's
   final level with the other boards at the same placement, since winners end higher just by
   living longer.
   This runs once for each rank of the Games list that has enough games: the default
   (Diamond+) goes to `data/stats.json`, the others to `data/stats-<rank>.json`
   (`stats-master.json` holds the Master+ games). My games and its coach always compare
   your games with the Diamond+ games.
   Each comp sheet splits the comp's games into builds (the flex 4- and 5-cost units and the
   emblems on the final board), and lists its traits with an emblem held or counted above
   their champions (an augment such as a Heart; traits that always do so by set rule are left
   out). The gaps of these subsets are measured against the comp's average with margins from
   resampling the games (200 draws), which also count the comp's own uncertainty. A comp
   whose name changed since the last stats (its main trait or its usual carry moved, say) keeps
   its old id when it has much the same units, and the links, stars and weekly plans of comps
   put together lead to the one that took them over. After an update of AutoTFT, the first
   start computes the stats and My games again from the games already on your computer.
5. **Augment tiers** (`autotft update`, and at start when the copy is over 12 hours old):
   MetaTFT's augment tier list, saved to `data/augment_stats.json` (see Augments above).
6. **Web app** (`autotft serve`): reads the stats of the rank picked in the Games list
   on every page load.

### Set 19 (Prismatic Tour) notes

- CommunityDragon has no Set 19 game data (its TFT section only has the Unreal client's
  images), so names come from Data Dragon and traits from match boards (see above).
- Match payloads carry neither a patch number (`game_version` is
  `TFT Unreal Version ?.?.?.?`) nor the augments players picked: the augment tier list is
  MetaTFT's (see above), and only the hero augments are measured from games.
- Two 5-cost champions are both named Akali: the pages call them "Akali (K/DA)" and
  "Akali (True Damage)".
- Team Planner codes use the v2 format since Set 18 (`02` + ten 3-digit hex indexes + set).
  CommunityDragon's `tftchampions-teamplanner.json` stops at Set 18, so the Set 19 indexes
  come from MetaTFT's set lookup (`codeValue`).

## Development

```
uv sync
uv run pytest
```

The tests fail if a Riot API key (`RGAPI-` and a UUID) is in any tracked file. To block such a
commit before it happens, turn on the repository's hook once: `git config core.hooksPath scripts/hooks`.

Settings can also come from environment variables: `AUTOTFT_DATA_DIR`,
`AUTOTFT_PLATFORMS`, `AUTOTFT_MIN_TIER`, `AUTOTFT_LOCALE`, `AUTOTFT_CDRAGON_CHANNEL`, `AUTOTFT_RIOT_ID`, `AUTOTFT_MY_PLATFORM`,
and `AUTOTFT_GAME_LOCALE`: the language of your game client (`fr_fr` by default, `en_us` for none),
in which the Augments page shows the augment names first and searches them.
