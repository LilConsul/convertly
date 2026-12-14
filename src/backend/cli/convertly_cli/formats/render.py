"""Rendering for `convertly formats`: the conversions table, options tables and missing tools.

In a terminal (RICH) everything sits in rounded panels styled from rich-click's theme, so it
looks like `--help`. PLAIN is a borderless table for scripts and never relies on colour: an
unavailable target carries a `*`, and a row that cannot convert at all ends with its reason.
"""

import functools
from collections import defaultdict
from typing import TYPE_CHECKING

from rich import box
from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich_click.rich_help_configuration import RichHelpConfiguration

from convertly_cli.common.output import Mode
from convertly_core.framework.options import kebab

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from convertly_core.framework.catalog_schemas import (
        Catalog,
        ConverterInfo,
        FormatRow,
        OptionInfo,
    )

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


@functools.cache
def _help_styles() -> RichHelpConfiguration:
    """rich-click's resolved theme, the one `--help` is drawn with."""
    config = RichHelpConfiguration.load_from_globals()
    config.apply_theme(force_default=True)
    return config


def _style(name: str) -> str:
    value = getattr(_help_styles(), name, "")
    return value if isinstance(value, str) else ""


def _panel(body: RenderableType, title: str) -> Panel:
    """A panel like rich-click's option panels: rounded, dim border, title on the left."""
    box_name = _style("style_options_panel_box") or "ROUNDED"
    return Panel(
        body,
        title=title,
        title_align="left",
        box=getattr(box, box_name, box.ROUNDED),
        border_style=_style("style_options_panel_border"),
        padding=(0, 1),
    )


def _grid() -> Table:
    return Table(box=None, show_header=False, show_edge=False, pad_edge=False, padding=(0, 1))


def _targets_text(row: FormatRow) -> Text:
    out = Text()
    for i, name in enumerate(shown_targets(row)):
        out.append(" " if i else "")
        out.append(name, style="dim" if name.endswith("*") else "")
    return out


def _rich_rows(rows: Sequence[FormatRow], categories: Mapping[str, str]) -> list[RenderableType]:
    """One panel per category, titled with its label: format → targets, or a dimmed reason."""
    panels: list[RenderableType] = []
    for category in dict.fromkeys(r.category for r in rows):
        grid = _grid()
        grid.add_column(no_wrap=True, style=_style("style_option"))
        grid.add_column(no_wrap=True, style="dim")
        grid.add_column(overflow="fold", ratio=1)
        for r in (r for r in rows if r.category == category):
            targets = _targets_text(r)
            if note := _note(r):
                targets.append(f" {note}", style="dim")
            grid.add_row(Text(r.format), Text("→"), targets)
        panels.append(_panel(grid, categories.get(category) or category.capitalize()))
    return panels


def _footnotes(rows: Sequence[FormatRow], mode: Mode) -> list[RenderableType]:
    notes = [note] if (note := _reencode_note(rows)) is not None else []
    if any(not t.available for r in rows for t in r.targets if t.format != r.format):
        notes.append(Text(_FOOTNOTE))
    if mode is Mode.RICH:
        for n in notes:
            n.stylize(_style("style_helptext") or "dim")
    return list(notes)


def render_rows(
    rows: Sequence[FormatRow], mode: Mode, *, categories: Mapping[str, str]
) -> RenderableType:
    """The conversions: panels per category in RICH, a From / To / Group table otherwise.

    `categories` maps a category to its label, the RICH panel title; a category missing from
    it is shown capitalized. The plain table keeps the category key, which people type.
    """
    if mode is Mode.RICH:
        return Group(*_rich_rows(rows, categories), *_footnotes(rows, mode))
    table = Table(box=None, show_edge=False, pad_edge=False)
    table.add_column("From", no_wrap=True)
    table.add_column("To", overflow="fold", ratio=1)
    table.add_column("Group", no_wrap=True)
    table.add_column("", overflow="fold")
    for r in rows:
        table.add_row(*_cells(r.format, " ".join(shown_targets(r)), r.category, _note(r)))
    return Group(table, *_footnotes(rows, mode))


def _allowed(o: OptionInfo) -> str:
    if o.choices is not None:
        return ", ".join(c.value for c in o.choices)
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


def _click_range(o: OptionInfo) -> str:
    """A range the way Click's help writes it: `1<=x<=100`, `0<x<1`, `x>=1`."""
    low = "" if o.minimum is None else f"{_number(o.minimum)}{'<' if o.exclusive_minimum else '<='}"
    high = (
        "" if o.maximum is None else f"{'<' if o.exclusive_maximum else '<='}{_number(o.maximum)}"
    )
    if low and not high:
        return f"x{'>' if o.exclusive_minimum else '>='}{_number(o.minimum or 0)}"
    return f"{low}x{high}" if low or high else ""


def option_flag(o: OptionInfo) -> str:
    """The option's CLI flag, spelled like `convert` spells it: `--quality`, `--x/--no-x`."""
    flag = kebab(o.name)
    return f"--{flag}/--no-{flag}" if o.type == "boolean" else f"--{flag}"


def _metavar(o: OptionInfo) -> str:
    """The type column of `--help`: `INTEGER RANGE [1<=x<=100]`, `[a|b]`, nothing for flags."""
    match o.type:
        case "boolean":
            return ""
        case "choice":
            return f"[{'|'.join(c.value for c in o.choices or [])}]"
        case kind if bounds := _click_range(o):
            return f"{kind.upper()} RANGE [{bounds}]"
        case kind:
            return kind.upper()


def _rich_help(o: OptionInfo) -> Text:
    """Description, then `[default: x]` dimmed, the way `--help` shows it."""
    out = Text(o.description, style=_style("style_option_help"))
    if (default := _default(o)) != "-":
        out.append(f" [default: {default}]", style=_style("style_option_default") or "dim")
    return out


def _rich_options(conv: ConverterInfo, title: str) -> Panel:
    grid = _grid()
    grid.add_column(no_wrap=True, style=_style("style_option"))
    grid.add_column(no_wrap=True, style=_style("style_metavar"))
    grid.add_column(overflow="fold", ratio=1)
    for o in conv.options:
        grid.add_row(Text(option_flag(o)), Text(_metavar(o)), _rich_help(o))
    return _panel(grid, title)


def render_options(conv: ConverterInfo, mode: Mode) -> RenderableType:
    """One converter's options: a panel like its `--help` panel in RICH, a table otherwise."""
    title = f"{conv.label} options"
    if not conv.options:
        return Text(f"{conv.label} has no options.")
    if mode is Mode.RICH:
        return _rich_options(conv, title)
    table = Table(title=title, title_justify="left", box=None, show_edge=False, pad_edge=False)
    table.add_column("Option", no_wrap=True)  # a flag is typed whole; never break it
    for name in ("Type", "Default", "Allowed"):
        table.add_column(name, overflow="fold")
    table.add_column("Description", overflow="fold", ratio=1)
    for o in conv.options:
        kind = "flag" if o.type == "boolean" else o.type
        table.add_row(*_cells(option_flag(o), kind, _default(o), _allowed(o), o.description))
    return table


def render_missing(cat: Catalog, mode: Mode) -> RenderableType:
    """Each missing requirement once, with the converters that need it."""
    needed_by: dict[str, set[str]] = defaultdict(set)
    for r in cat.formats:
        for t in r.targets:
            if t.reason is not None:
                needed_by[t.reason].add(t.converter)
    if not needed_by:
        return Text("Missing tools: none, every conversion can run here.")
    if mode is Mode.RICH:
        grid = _grid()
        grid.add_column(overflow="fold", ratio=1)
        grid.add_column(no_wrap=True, style="dim")
        for reason, convs in sorted(needed_by.items()):
            grid.add_row(Text(reason), Text(f"needed by: {', '.join(sorted(convs))}"))
        return _panel(grid, "Missing tools")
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
