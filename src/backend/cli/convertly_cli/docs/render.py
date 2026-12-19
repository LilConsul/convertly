"""The Markdown reference built from the catalog: no dates, no machine paths, so it is stable."""

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from convertly_core.framework.catalog_schemas import Catalog, ConverterInfo, OptionInfo

_NONE = "-"


def _cell(text: str) -> str:
    """Text safe inside a table cell: no pipe, no line break."""
    return " ".join(text.replace("|", "\\|").split())


def _code_list(values: list[str]) -> str:
    return ", ".join(f"`{v}`" for v in values) or _NONE


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = [f"| {' | '.join(header)} |", f"|{'|'.join(':--' for _ in header)}|"]
    lines.extend(f"| {' | '.join(row)} |" for row in rows)
    return lines


def _formats(cat: Catalog) -> list[str]:
    labels = {c.name: c.label for c in cat.categories}
    rows = [
        [
            _cell(f.label),
            _cell(labels.get(f.category, f.category)),
            _code_list(f.extensions),
            _code_list(f.aliases),
            f"`{f.mime}`",
        ]
        for f in cat.formats
    ]
    header = ["Format", "Category", "Extensions", "Aliases", "MIME"]
    return ["## Formats", "", *_table(header, rows)]


def _conversions(cat: Catalog, *, status: bool) -> list[str]:
    header = ["Source", "Target", "Converter"]
    rows = [
        [f"`{f.format}`", f"`{t.format}`", f"`{t.converter}`"]
        for f in cat.formats
        for t in f.targets
    ]
    if status:
        header.append("Status")
        targets = [t for f in cat.formats for t in f.targets]
        for row, t in zip(rows, targets, strict=True):
            row.append("available" if t.available else _cell(f"unavailable: {t.reason}"))
    return ["## Conversions", "", *_table(header, rows)]


def _range(option: OptionInfo) -> str:
    if option.minimum is None and option.maximum is None:
        return _NONE
    low = _NONE if option.minimum is None else f"{option.minimum:g}"
    high = _NONE if option.maximum is None else f"{option.maximum:g}"
    open_low = "(" if option.exclusive_minimum else "["
    close = ")" if option.exclusive_maximum else "]"
    return f"`{open_low}{low}, {high}{close}`"


def _default(option: OptionInfo) -> str:
    if not option.has_default or option.default is None:
        return _NONE
    return f"`{json.dumps(option.default)}`"


def _converter(converter: ConverterInfo) -> list[str]:
    rows = [
        [
            f"`{o.name}`",
            o.type,
            _default(o),
            _range(o),
            _code_list([c.value for c in o.choices or []]),
            "all" if o.targets is None else _code_list(o.targets),
            _cell(o.description),
        ]
        for o in converter.options
    ]
    header = ["Option", "Type", "Default", "Range", "Choices", "Targets", "Description"]
    body = _table(header, rows) if rows else ["No options."]
    return [f"### {_cell(converter.label)} (`{converter.name}`)", "", *body]


def markdown(cat: Catalog, *, status: bool = True) -> str:
    """The reference for `cat` as Markdown, ending with a newline.

    `status=False` leaves out whether each conversion works on this machine, for a text that is
    the same everywhere (`docs/formats.md`).
    """
    converters: list[str] = ["## Converters"]
    for converter in cat.converters:
        converters += ["", *_converter(converter)]
    sections = [
        ["# Convertly formats"],
        _formats(cat),
        _conversions(cat, status=status),
        converters,
    ]
    return "\n\n".join("\n".join(s) for s in sections) + "\n"
