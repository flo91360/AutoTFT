"""AutoTFT: a personal Teamfight Tactics coach.

AutoTFT builds its own meta statistics from the official Riot API (high-elo
matches of the current patch), groups final boards into comps, and serves comp
sheets with Team Planner codes on a local web page.

It follows Riot's third-party rules for TFT: everything it shows is computed
before the game from public match data. It never reads the game client, never
tracks opponents and never acts in the game.
"""

__version__ = "0.1.0"
