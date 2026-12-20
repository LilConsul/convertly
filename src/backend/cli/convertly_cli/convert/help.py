"""The options part of `convert --help` and `clip --help`: flags in groups, the converter's first."""

import inspect
from typing import TYPE_CHECKING, Any

from rich.padding import Padding
from rich.table import Table
from rich.text import Text
from rich_click.rich_panel import RichOptionPanel, RichPanel, construct_panels

from convertly_cli.convert.options import converter_options, converter_panel
from convertly_core.formats import normalize_format
from convertly_core.framework import registry

if TYPE_CHECKING:
    import rich_click

    from convertly_core.framework.converter import Converter

# Every flag of `convert` and `clip` belongs to one group; one left out gets an "Options" panel.
_GROUPS = {
    "Output": (
        "--to",
        "--output-dir",
        "--name",
        "--overwrite",
        "--skip-existing",
        "--update",
        "--replace",
        "--keep-times",
    ),
    "Several files": ("--recursive", "--jobs", "--fail-fast"),
    "When done": ("--open", "--reveal", "--notify"),
    "General": (
        "--dry-run",
        "--quiet",
        "--verbose",
        "--json",
        "--log-file",
        "--no-color",
        "--help",
    ),
}
_EXAMPLE_TARGET = "jpg"  # the hint's target when the file can become one: everybody knows it


def option_panels() -> list[RichPanel[Any, Any]]:
    """One help panel per group; `write_options` leaves out those the command has no flag of."""
    return [RichOptionPanel(name, options=list(flags)) for name, flags in _GROUPS.items()]


def write_options(  # noqa: PLR0913 - everything after `formatter` is keyword-only
    command: rich_click.RichCommand,
    ctx: rich_click.RichContext,
    formatter: rich_click.RichHelpFormatter,
    *,
    cls: type[Converter] | None,
    source: str | None,
    target: str | None,
    file: str | None,
) -> None:
    """Write the converter's options under its description, then the command's own groups.

    The converter's panel is titled with the conversion. With a source and no target yet, a
    hint on how to see the converter's options comes first.
    """
    encoding = formatter.console.encoding
    own = None if cls is None else converter_panel(cls)
    panels = construct_panels(command, ctx, formatter)
    # Panels made from options alone come after the declared ones; the converter's goes on top.
    panels.sort(key=lambda p: p.name != own)
    if source is not None and target is None:
        _write_hint(ctx, formatter, source, file)
    for panel in panels:
        if panel.name == own and cls is not None:
            panel.help = _description(cls)
            if source is not None and target is not None:
                arrow = "→" if _prints("→", encoding) else "to"
                pair = f"{source.upper()} {arrow} {normalize_format(target).upper()}"
                panel.name = f"{own} (only for {pair})"
        shown = panel.render(command, ctx, formatter)
        if not isinstance(shown.renderable, Table) or shown.renderable.rows:
            formatter.write(shown)


def _description(cls: type[Converter]) -> str | None:
    """The converter's docstring, each paragraph on one line so that the panel wraps it.

    The same text as the `description` of its JSON schema, which Pydantic takes from it.
    """
    if cls.__doc__ is None:
        return None
    paragraphs = inspect.cleandoc(cls.__doc__).split("\n\n")
    return "\n\n".join(" ".join(paragraph.split()) for paragraph in paragraphs)


def _write_hint(
    ctx: rich_click.RichContext,
    formatter: rich_click.RichHelpFormatter,
    source: str,
    file: str | None,
) -> None:
    target = _example_target(source)
    if target is None:
        return
    words = ["convertly"] if file is not None else [ctx.command_path]
    if file is not None:
        words.append(_quoted(file) if _prints(file, formatter.console.encoding) else "FILE")
    example = " ".join([*words, "-t", target, "--help"])
    lead = f"{source.upper()} has more options, depending on the target. Add one to see them:\n"
    # A Text, so that brackets in a file name are not read as markup.
    hint = Text.assemble(lead, (example, formatter.config.style_option))
    formatter.write(Padding(hint, (0, 1, 1, 1)))


def _example_target(source: str) -> str | None:
    """A target whose converter has options, or None when `source` has no such target."""
    with_options = [cls.name for cls in registry.classes() if converter_options(cls)]
    targets = [c.target for c in registry.conversions_for(with_options) if c.source == source]
    if _EXAMPLE_TARGET in targets:
        return _EXAMPLE_TARGET
    return next((t for t in targets if t != source), None)


def _quoted(file: str) -> str:
    """`file` as it can be typed in a shell: in quotes when it has more than plain characters."""
    plain = all(c.isalnum() or c in "._-/\\:~" for c in file)
    return file if plain else f'"{file}"'


def _prints(text: str, encoding: str) -> bool:
    try:
        text.encode(encoding)
    except UnicodeEncodeError:
        return False
    return True
