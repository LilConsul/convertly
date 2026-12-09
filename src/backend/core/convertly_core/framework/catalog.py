"""Lookups over formats and the conversions between them, for help, errors and pickers."""

import difflib
from dataclasses import dataclass

from convertly_core.formats import FORMATS
from convertly_core.formats import normalize_format as _normalize
from convertly_core.framework import registry


@dataclass(frozen=True, slots=True)
class Target:
    """A format reachable from (or leading to) another one.

    Attributes:
        format: Canonical name of the other format.
        converter: Name of the converter that does the conversion.
        reason: What is missing on this machine, or None if it works.
    """

    format: str
    converter: str
    reason: str | None = None

    @property
    def available(self) -> bool:
        """True if the conversion works on this machine."""
        return self.reason is None


def _canonical(name: str) -> str | None:
    try:
        return _normalize(name)
    except ValueError:
        return None


def _collect(name: str, *, forward: bool) -> list[Target]:
    """Targets of source `name` when `forward`, else sources of target `name`."""
    found = [
        Target(c.target if forward else c.source, c.converter)
        for c in registry.supported()
        if (c.source if forward else c.target) == name
    ]
    found += [
        Target(u.target if forward else u.source, u.converter, u.reason)
        for u in registry.unavailable()
        if (u.source if forward else u.target) == name
    ]
    return sorted(found, key=lambda t: (not t.available, t.format))


def targets_for(source: str) -> list[Target]:
    """Formats `source` converts to: available first, then by name. Unknown source gives []."""
    canonical = _canonical(source)
    return [] if canonical is None else _collect(canonical, forward=True)


def sources_for(target: str) -> list[Target]:
    """Formats that convert to `target`; `Target.format` is the source. Unknown gives []."""
    canonical = _canonical(target)
    return [] if canonical is None else _collect(canonical, forward=False)


def format_names() -> dict[str, str]:
    """Every format name and alias, mapped to its canonical name."""
    names: dict[str, str] = {}
    for name, cls in FORMATS.items():
        names[name] = name
        names.update(dict.fromkeys(cls.aliases, name))
    return names


def suggest_format(text: str, n: int = 3) -> list[str]:
    """Canonical format names close to what was typed, best first, without duplicates.

    A name that is known once a leading dot and case are dropped (`.PNG`) is the only suggestion.
    """
    typed = text.strip().removeprefix(".").lower()
    names = format_names()
    if typed in names:
        return [names[typed]]
    out: list[str] = []
    for name in difflib.get_close_matches(typed, names, n=n, cutoff=0.6):
        canonical = names[name]
        if canonical not in out:
            out.append(canonical)
    return out[:n]
