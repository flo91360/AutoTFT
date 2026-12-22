"""What every page shares: the menu, and links that keep the mode of their tab.

The mode (ranked or Double Up) travels in the address: each link of a page carries the mode
the page was drawn for. Two tabs can then show two modes side by side, and a cookie only
says which one to open first.
"""

from __future__ import annotations

import re

from dataclasses import dataclass

from autotft.config import MODES


@dataclass(frozen=True)
class Page:
    key: str  # the "page" value its template gets
    path: str
    label: str
    about: str = ""


@dataclass(frozen=True)
class Entry:
    """One entry of the menu: its first page opens on a click, the others show next to it."""

    label: str
    pages: tuple[Page, ...]

    def has(self, key: str) -> bool:
        return any(page.key == key for page in self.pages)


MENU = (
    Entry("Comps", (
        Page("comps", "/", "Tier list", "Every comp, best average place first"),
        Page("focus", "/focus", "Second screen", "One comp on one page, to read at a glance"),
        Page("compare", "/compare", "Compare", "Two comps side by side"),
    )),
    Entry("Guides", (
        Page("early", "/early", "Early game", "The level-4 board of each good comp, and the openers"),
        Page("picks", "/picks", "Early picks", "The comps your favourite openers lead to"),
        Page("items", "/items", "Items", "What each component leads to, and who holds each item best"),
        Page("augments", "/augments", "Augments", "The augment tier list"),
        Page("basics", "/basics", "Basics", "Economy and levels: interest, the level by stage, the level plans"),
    )),
    Entry("Train", (
        Page("openings", "/openings", "Opening trainer", "Practise choosing a comp at 2-1"),
        Page("quiz", "/quiz", "Quiz", "A few questions a day on the patch"),
        Page("sheet", "/sheet", "Revision", "Your comps on one page, and what the patch changed"),
    )),
    Entry("My games", (
        Page("me", "/me", "My games", "Your results, and what to change"),
        Page("refs", "/refs", "References", "The last games of the players you learn from"),
    )),
)


def menu(stats: dict | None, references: list[str], augments: bool = True) -> list[Entry]:
    """The menu's four entries, without the pages that have nothing to show yet."""
    hidden = {key for key, needs in (("sheet", stats), ("refs", references), ("augments", augments)) if not needs}
    return [Entry(e.label, tuple(p for p in e.pages if p.key not in hidden)) for e in MENU]


# A link or a form to a page of AutoTFT: its path, its query and its anchor.
LINK = re.compile(r'(?P<start>\s(?:href|action)=")(?P<path>/(?!/|static/|api/)[^"?#]*)(?P<query>\?[^"#]*)?(?P<anchor>#[^"]*)?"')


def with_mode(url: str, mode: str, amp: str = "&") -> str:
    """``url`` with ``mode`` in its query, unless it already names one."""
    address, _, anchor = url.partition("#")
    path, _, query = address.partition("?")
    if any(part.startswith("mode=") for part in re.split(r"&(?:amp;)?", query)):
        return url
    query = f"{query}{amp}mode={mode}" if query else f"mode={mode}"
    return f"{path}?{query}" + (f"#{anchor}" if anchor else "")


def keep_mode(html: str, mode: str) -> str:
    """The page with its mode written in each of its links and forms."""
    if mode not in MODES:
        raise ValueError(f"Unknown mode {mode!r}")

    def link(m: re.Match) -> str:
        url = m["path"] + (m["query"] or "") + (m["anchor"] or "")
        return f'{m["start"]}{with_mode(url, mode, amp="&amp;")}"'

    return LINK.sub(link, html)
