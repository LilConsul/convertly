"""The right-click menu as plain data: which targets each file extension offers.

Everything comes from core's catalog, so a new converter shows up with no change here.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

from convertly_core.formats import FORMATS
from convertly_core.framework.catalog import catalog

MAX_TARGETS = 8


@dataclass(frozen=True, slots=True)
class Entry:
    """One submenu item: the target format's name and its display label."""

    target: str
    label: str


type Menu = dict[str, tuple[Entry, ...]]
"""Entries by extension, with its dot (`.jpg`)."""


def _rank(source: str, target: str) -> tuple[bool, str]:
    """Sort key: the source's own category first, then by name."""
    return FORMATS[target].category != FORMATS[source].category, target


def build_menu() -> Menu:
    """The entries for every extension that has a target that can run here.

    A format's own name is never offered. When two formats share an extension, the first
    format in the catalog that has targets keeps it (the catalog sorts by category, then name).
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


def common_entries(sources: Sequence[str]) -> tuple[Entry, ...]:
    """Targets shared by every source format, with no target-count limit."""
    if not sources:
        return ()

    shared: set[str] | None = None
    for source in sources:
        row = next(
            (item for item in catalog().formats if item.format == source),
            None,
        )
        if row is None:
            return ()
        targets = {target.format: target.label for target in row.targets if target.available}
        targets.pop(source, None)
        if not targets:
            return ()
        names = set(targets)
        shared = names if shared is None else shared & names
        if not shared:
            break
    if shared is None or not shared:
        return ()
    first = sources[0]
    labels = {}
    for source in sources:
        row = next(item for item in catalog().formats if item.format == source)
        labels.update({target.format: target.label for target in row.targets if target.available})
    return tuple(
        Entry(target, labels[target])
        for target in sorted(shared, key=lambda target: _rank(first, target))
    )
