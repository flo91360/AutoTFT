"""How each mode counts the places of a game.

A ranked game has eight places. In Double Up, Riot numbers the players from 1 to 8 too, the two
partners of a team side by side (1 and 2 for the winners), but they share their health and go out
together. Over 3,664 teams (December 2026) nothing tells the first of the two from the second:
same level, same gold left, same round. So your Double Up games count by the place of the team,
1 to 4, for the averages and for the coach.
"""

from __future__ import annotations

from dataclasses import dataclass

from autotft.config import DOUBLE_UP


@dataclass(frozen=True)
class Places:
    """The places of a mode, from 1 to ``last``."""

    last: int

    @property
    def top(self) -> int:
        """The last place of the top half, the one that keeps your LP even."""
        return self.last // 2

    @property
    def average(self) -> float:
        return (self.last + 1) / 2

    def of(self, placement: int) -> int:
        """Riot's place of a player (1 to 8) as the mode counts it."""
        return (int(placement) * self.last + 7) // 8

    def average_of(self, placement: float) -> float:
        """An average of Riot's places as the mode counts it: in a team, a player gets the first of
        the two places as often as the second."""
        return placement * self.last / 8 + (8 - self.last) / 16

    def gap(self, places: float) -> float:
        """A gap between two averages, thought out on 1 to 8, as the mode counts it."""
        return places * self.last / 8

    def shade(self, place: int) -> int:
        """The colour of a place among the eight of a ranked game: green to the top half, the last
        place as red as an 8th."""
        return round((place - 1) * 7 / (self.last - 1)) + 1


PLAYERS = Places(8)
TEAMS = Places(4)


def places_of(mode: str) -> Places:
    return TEAMS if mode == DOUBLE_UP else PLAYERS
