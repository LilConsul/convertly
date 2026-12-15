"""The right-click menu as plain data: which targets each file extension offers.

Everything comes from core's catalog, so a new converter shows up with no change here.
"""

from dataclasses import dataclass

from convertly_core.formats import CATEGORIES, FORMATS
from convertly_core.framework.catalog import catalog

MAX_TARGETS = 8


@dataclass(frozen=True, slots=True)
class Entry:
    """One submenu item: the target format's name and its display label."""

    target: str
    label: str


type Menu = dict[str, tuple[Entry, ...]]
"""Entries by extension, with its dot (`.jpg`)."""


def _rank(source: str, target: str) -> tuple[bool, int, str]:
    """Sort key: the source's own category first, then categories in their order, then by name."""
    category = FORMATS[target].category
    return category != FORMATS[source].category, list(CATEGORIES).index(category), target


def build_menu() -> Menu:
    """The entries for every extension that has a target that can run here.

    A format's own name is never offered. When two formats share an extension, the first
    one in the catalog keeps it.
    """
    menu: Menu = {}
    for row in catalog().formats:
        available = {t.format: t.label for t in row.targets if t.available}
        available.pop(row.format, None)
        if not available:
            continue
        ordered = sorted(available, key=lambda target: _rank(row.format, target))
        entries = tuple(Entry(t, available[t]) for t in ordered[:MAX_TARGETS])
        for extension in row.extensions:
            menu.setdefault(extension.lower(), entries)
    return menu
