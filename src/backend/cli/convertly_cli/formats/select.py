"""Which rows and converters `convertly formats` shows, from its QUERY or its flags.

A QUERY is guessed at (a file first, then `catalog.resolve`); flags never guess: each one only
accepts its own kind of name. Problems come back as a `Failure` for the printer to render.
"""

import difflib
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from convertly_cli.common.errors import cannot_read
from convertly_cli.common.exit_codes import CliCode
from convertly_cli.common.output import Failure
from convertly_core.errors import ConvertlyError, ErrorCode
from convertly_core.formats import CATEGORIES, FORMATS, detect_format
from convertly_core.framework.catalog import resolve, suggest_format

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_core.framework.catalog import Match
    from convertly_core.framework.catalog_schemas import Catalog, ConverterInfo, FormatRow


@dataclass(frozen=True, slots=True)
class Selection:
    """What to show.

    Attributes:
        rows: The table rows.
        converters: Converters whose options tables follow the table.
        lead: Lines before the table ("photo.png: png (image)").
        trail: Lines after it ("These convert to jpg: ...", "No conversions from pdf yet.").
        match: What the QUERY resolved to; None for flags or no query.
    """

    rows: list[FormatRow]
    converters: list[ConverterInfo] = field(default_factory=list)
    lead: list[str] = field(default_factory=list)
    trail: list[str] = field(default_factory=list)
    match: Match | None = None


def _usage(message: str, suggestions: Sequence[str] = ()) -> Failure:
    hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
    return Failure(CliCode.USAGE, f"{message}{hint}", [], list(suggestions), None)


def _described(fmt: str) -> str:
    return f"{fmt} ({FORMATS[fmt].category})"


def _rows_from(cat: Catalog, fmts: Sequence[str]) -> list[FormatRow]:
    return [r for r in cat.formats if r.format in fmts]


def _by_converter(rows: Sequence[FormatRow], names: Sequence[str]) -> list[FormatRow]:
    """Rows cut down to the targets of the named converters; rows left empty are dropped."""
    out: list[FormatRow] = []
    for r in rows:
        targets = [t for t in r.targets if t.converter in names]
        if targets:
            out.append(r.model_copy(update={"targets": targets}))
    return out


def _sources_of(cat: Catalog, fmt: str) -> list[str]:
    return [
        r.format for r in cat.formats if r.format != fmt and any(t.format == fmt for t in r.targets)
    ]


def _for_format(cat: Catalog, fmt: str, lead: list[str], match: Match | None) -> Selection:
    rows = _rows_from(cat, [fmt])
    trail = [] if rows else [f"No conversions from {fmt} yet."]
    if sources := _sources_of(cat, fmt):
        trail.append(f"These convert to {fmt}: {' '.join(sources)}")
    return Selection(rows, lead=lead, trail=trail, match=match)


def _for_file(cat: Catalog, path: Path) -> Selection | Failure:
    try:
        fmt = detect_format(path)
    except ConvertlyError as err:
        return Failure(err.code, str(err), [], [], None)
    except OSError as err:  # unreadable, locked: an input problem like the ones core reports
        return Failure(ErrorCode.INVALID_INPUT, cannot_read(path, err), [], [], None)
    return _for_format(cat, fmt, [f"{path.name}: {_described(fmt)}"], None)


def _for_names(cat: Catalog, m: Match) -> Selection:
    """A category and/or converter: their rows, and the options of the converters involved."""
    if m.categories:
        rows = [r for r in cat.formats if r.category in m.categories]
        empty = f"No conversions from {' or '.join(m.categories)} files yet."
    else:
        rows = _by_converter(cat.formats, m.converters)
        empty = f"No conversions by {' or '.join(m.converters)} yet."
    convs = [
        c for c in cat.converters if c.name in m.converters or set(c.categories) & set(m.categories)
    ]
    return Selection(rows, convs, trail=[] if rows else [empty], match=m)


def from_query(cat: Catalog, query: str) -> Selection | Failure:
    """What QUERY names.

    An existing file comes first, then a format, category, converter, extension or MIME type.
    """
    if not query.strip():
        return _usage("give a format, category, converter or file to look up.")
    path = Path(query)
    if path.is_file():
        return _for_file(cat, path)
    m = resolve(query)
    match m.via:
        case "format":
            return _for_format(cat, m.formats[0], [], m)
        case "extension" | "mime":
            lead = [f"{query.strip()} is {_described(f)}" for f in m.formats]
            sel = _for_format(cat, m.formats[0], lead, m)
            return Selection(_rows_from(cat, m.formats), lead=lead, trail=sel.trail, match=m)
        case "category" | "converter":
            return _for_names(cat, m)
        case _:
            return _usage(f"no format, category or converter named '{query}'.", m.suggestions)


def _format_flag(flag: str, value: str) -> str | Failure:
    m = resolve(value)
    if m.via != "format":
        return _usage(f"{flag}: unknown format '{value}'.", suggest_format(value))
    return m.formats[0]


def _group_flag(value: str) -> str | Failure:
    typed = value.strip().lower()
    if typed in CATEGORIES:
        return typed
    close = difflib.get_close_matches(typed, list(CATEGORIES), n=3, cutoff=0.6)
    return _usage(f"--group: unknown category '{value}'.", close)


def _converter_flag(cat: Catalog, value: str) -> str | Failure:
    names = [c.name for c in cat.converters]
    typed = value.strip().lower()
    if typed in names:
        return typed
    close = difflib.get_close_matches(typed, names, n=3, cutoff=0.6)
    return _usage(f"--converter: unknown converter '{value}'.", close)


@dataclass(frozen=True, slots=True)
class Filters:
    """The `formats` flags as typed; None for a flag that was not given."""

    source: str | None = None
    target: str | None = None
    group: str | None = None
    converter: str | None = None

    def given(self) -> bool:
        """Whether any filter flag was given."""
        return any(v is not None for v in (self.source, self.target, self.group, self.converter))


def _empty_line(source: str | None, target: str | None, group: str | None, conv: str | None) -> str:
    if source is not None:
        return f"No conversions from {source} yet."
    if target is not None:
        return f"No conversions to {target} yet."
    if group is not None:
        return f"No conversions from {group} files yet."
    return f"No conversions by {conv} yet."


def from_flags(cat: Catalog, f: Filters) -> Selection | Failure:
    """Rows matching every given flag (AND); `--converter` also shows its options."""
    source = None if f.source is None else _format_flag("--from", f.source)
    target = None if f.target is None else _format_flag("--to", f.target)
    group = None if f.group is None else _group_flag(f.group)
    conv = None if f.converter is None else _converter_flag(cat, f.converter)
    for value in (source, target, group, conv):
        if isinstance(value, Failure):
            return value
    rows = list(cat.formats)
    if source is not None:
        rows = [r for r in rows if r.format == source]
    if target is not None:
        rows = [r for r in rows if any(t.format == target for t in r.targets)]
    if group is not None:
        rows = [r for r in rows if r.category == group]
    convs: list[ConverterInfo] = []
    if isinstance(conv, str):
        rows = _by_converter(rows, [conv])
        convs = [c for c in cat.converters if c.name == conv]
    trail = [] if rows else [_empty_line(_s(source), _s(target), _s(group), _s(conv))]
    return Selection(rows, convs, trail=trail)


def _s(value: str | Failure | None) -> str | None:
    return value if isinstance(value, str) else None
