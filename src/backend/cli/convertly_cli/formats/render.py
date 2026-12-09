"""Rendering for `convertly formats`: the conversions table, options tables and missing tools.

Plain mode never relies on colour: an unavailable target carries a `*`, and a row that cannot
convert at all ends with its reason in parentheses.
"""

from collections import defaultdict
from typing import TYPE_CHECKING

from rich import box
from rich.console import Console, Group, RenderableType
from rich.table import Table
from rich.text import Text

from convertly_cli.common.output import Mode

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_core.framework.catalog import Catalog, ConverterInfo, FormatRow, OptionInfo

_FOOTNOTE = "* needs a missing tool; run `convertly formats --all` for install hints"


def shown_targets(row: FormatRow) -> list[str]:
    """The targets the table lists: the row's own format left out, unavailable ones with `*`."""
    return [
        t.format if t.available else f"{t.format}*" for t in row.targets if t.format != row.format
    ]


def _reencodes(row: FormatRow) -> bool:
    return any(t.format == row.format for t in row.targets)


def _unavailable_reason(row: FormatRow) -> str | None:
    """The reason of a row whose every target is unavailable, else None."""
    if not row.targets or any(t.available for t in row.targets):
        return None
    return row.targets[0].reason


def _note(row: FormatRow) -> str:
    reason = _unavailable_reason(row)
    return "" if reason is None else f"({reason})"


def _reencode_note(rows: Sequence[FormatRow]) -> Text | None:
    """One line naming the formats that can also be converted to themselves."""
    names = [r.format for r in rows if _reencodes(r)]
    if not names:
        return None
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    return Text(
        f"{listed} can also be re-encoded to {'itself' if len(names) == 1 else 'themselves'}"
        " (same format, new options)."
    )


def _cells(*values: str) -> list[Text]:
    """Table cells as Text: rich would read a plain str as markup and drop `[image]`."""
    return [Text(v) for v in values]


def render_rows(rows: Sequence[FormatRow], mode: Mode) -> RenderableType:
    """The From / To / Group table, with its footnotes."""
    table = Table(
        box=box.SIMPLE_HEAD if mode is Mode.RICH else None,
        show_edge=False,
        pad_edge=False,
        header_style="bold" if mode is Mode.RICH else "",
    )
    table.add_column("From", no_wrap=True)
    table.add_column("To", overflow="fold", ratio=1)
    table.add_column("Group", no_wrap=True)
    table.add_column("", overflow="fold")
    starred = False
    for r in rows:
        targets = shown_targets(r)
        starred = starred or any(t.endswith("*") for t in targets)
        dim = mode is Mode.RICH and _unavailable_reason(r) is not None
        table.add_row(
            *_cells(r.format, " ".join(targets), r.category, _note(r)),
            style="dim" if dim else None,
        )
    notes = [note] if (note := _reencode_note(rows)) is not None else []
    if starred:
        notes.append(Text(_FOOTNOTE))
    return Group(table, *notes)


def _allowed(o: OptionInfo) -> str:
    if o.choices is not None:
        return ", ".join(o.choices)
    low, high = o.minimum, o.maximum
    if low is not None and high is not None and not (o.exclusive_minimum or o.exclusive_maximum):
        return f"{_number(low)}-{_number(high)}"
    parts: list[str] = []
    if low is not None:
        parts.append(f"{'>' if o.exclusive_minimum else '>='}{_number(low)}")
    if high is not None:
        parts.append(f"{'<' if o.exclusive_maximum else '<='}{_number(high)}")
    return ", ".join(parts) or "-"


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _default(o: OptionInfo) -> str:
    if not o.has_default or o.default is None:
        return "-"
    if isinstance(o.default, bool):
        return "on" if o.default else "off"
    return str(o.default)


def render_options(conv: ConverterInfo, mode: Mode) -> RenderableType:
    """One converter's options: flag, type, default, allowed values and description."""
    title = f"{conv.name.capitalize()} options"
    if not conv.options:
        return Text(f"{conv.name.capitalize()} has no options.")
    table = Table(
        title=title,
        title_justify="left",
        box=box.SIMPLE_HEAD if mode is Mode.RICH else None,
        show_edge=False,
        pad_edge=False,
        header_style="bold" if mode is Mode.RICH else "",
        title_style="bold" if mode is Mode.RICH else "",
    )
    table.add_column("Option", no_wrap=True)  # a flag is typed whole; never break it
    for name in ("Type", "Default", "Allowed"):
        table.add_column(name, overflow="fold")
    table.add_column("Description", overflow="fold", ratio=1)
    for o in conv.options:
        kind = "flag" if o.type == "boolean" else o.type
        table.add_row(*_cells(o.flag, kind, _default(o), _allowed(o), o.description))
    return table


def render_missing(cat: Catalog) -> RenderableType:
    """Each missing requirement once, with the converters that need it."""
    needed_by: dict[str, set[str]] = defaultdict(set)
    for r in cat.formats:
        for t in r.targets:
            if t.reason is not None:
                needed_by[t.reason].add(t.converter)
    if not needed_by:
        return Text("Missing tools: none, every conversion can run here.")
    lines = [Text("Missing tools")]
    lines += [
        Text(f"  {reason}  (needed by: {', '.join(sorted(convs))})")
        for reason, convs in sorted(needed_by.items())
    ]
    return Group(*lines)


def show(renderables: Sequence[RenderableType | str], mode: Mode) -> None:
    """Print to stdout; colour only in RICH mode, nothing interpreted as markup."""
    plain = mode is not Mode.RICH
    console = Console(no_color=plain, markup=False, highlight=False, emoji=False, soft_wrap=False)
    for item in renderables:
        console.print(Text(item) if isinstance(item, str) else item)
