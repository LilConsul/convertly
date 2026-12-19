"""The right-click menu as plain data: the targets a file extension or a selection offers.

Windows shows a submenu per file extension; macOS lists the targets every selected file shares.

Everything comes from core's catalog, so a new converter shows up with no change here.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from convertly_core.formats import FORMATS
from convertly_core.framework.catalog import catalog

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_core.framework.catalog_schemas import FormatRow

MAX_TARGETS = 8
# A TypeScript source far more often than a video. Converting such a video by name still works.
_NOT_OURS = frozenset({".ts"})
ICONS = Path(__file__).parent / "icons"
"""The menu's icons, made from the favicon: `convertly.ico` (Windows) and a template PNG (macOS)."""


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
            if extension.lower() not in _NOT_OURS:
                menu.setdefault(extension.lower(), entries)
    return menu


def common_entries(
    sources: Sequence[str], rows: Sequence[FormatRow] | None = None
) -> tuple[Entry, ...]:
    """The targets every one of `sources` can become here, ranked for the first; not cut.

    A source's own format is never offered: the result would replace nothing and only fail.
    `rows` is the catalog's formats, when the caller has them already.
    """
    by_format = {row.format: row for row in (catalog().formats if rows is None else rows)}
    labels: dict[str, str] = {}
    shared: set[str] | None = None
    for source in sources:
        row = by_format.get(source)
        available = {} if row is None else {t.format: t.label for t in row.targets if t.available}
        labels |= available
        shared = set(available) if shared is None else shared & set(available)
    if shared is None or not shared:
        return ()
    shared -= set(sources)
    ranked = sorted(shared, key=lambda target: _rank(sources[0], target))
    return tuple(Entry(target, labels[target]) for target in ranked)
