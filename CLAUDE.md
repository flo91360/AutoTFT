# AutoTFT: rules for Claude sessions

AutoTFT is Florian's personal TFT coach: meta comps from finished high-elo ranked games
(Riot API), a local web page, and an auto-update after each patch. See README.md.

## Standing rules

- **Merge a pull request as soon as its CI is green.** Florian's rule (2026-12-07). Use a
  merge commit (`merge_method=merge`), not a squash, so stacked branches stay fast-forwardable.
  A red CI is fixed first, never skipped: no disabled or skipped tests to get green.
- **Never commit secrets.** The Riot API key lives in `.env` (git-ignored) or the environment.
- **Compliant coach mode.** Nothing is computed from a game in progress. Stats come from
  finished games only, and the app follows Riot's TFT policy
  (https://developer.riotgames.com/docs/tft): no scouting, no real-time data, no suggestion
  based on the player's current game state. Static references (tier list, items to comps)
  and post-game analysis are fine.

## Working on the code

- `uv sync`, then `uv run pytest` before every push. CI runs the same on Ubuntu and Windows.
- The app's UI and the code are in English; Florian writes in French.
