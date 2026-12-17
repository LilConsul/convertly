"""`convertly formats`: what Convertly can convert, searchable, with each converter's options."""

import json
import os
import sys
from typing import TYPE_CHECKING

import click
import rich_click

from convertly_cli.common.exit_codes import CliCode
from convertly_cli.common.output import Failure, Mode, Printer, choose_mode, show
from convertly_cli.completion import values
from convertly_cli.formats.render import render_missing, render_options, render_rows
from convertly_cli.formats.select import Filters, Selection, from_flags, from_query
from convertly_core.framework.catalog import catalog
from convertly_core.framework.catalog_schemas import Catalog

if TYPE_CHECKING:
    from rich.console import RenderableType


@click.command(cls=rich_click.RichCommand)
@click.argument("query", required=False, shell_complete=values.query)
@click.option(
    "--from",
    "source",
    metavar="FORMAT",
    shell_complete=values.format_names_items,
    help="Only this source format.",
)
@click.option(
    "--to",
    "target",
    metavar="FORMAT",
    shell_complete=values.format_names_items,
    help="Only sources that convert to FORMAT.",
)
@click.option(
    "--group",
    metavar="CATEGORY",
    shell_complete=values.categories,
    help="Only this category (image, audio, ...).",
)
@click.option(
    "--converter",
    metavar="NAME",
    shell_complete=values.converters,
    help="Only this converter, with its options.",
)
@click.option(
    "--all", "show_all", is_flag=True, help="Also list missing tools and how to install them."
)
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
@click.option("--no-color", is_flag=True, help="Print without colour or escapes.")
def formats(  # noqa: PLR0913 - one parameter per flag
    query: str | None,
    *,
    source: str | None,
    target: str | None,
    group: str | None,
    converter: str | None,
    show_all: bool,
    as_json: bool,
    no_color: bool,
) -> None:
    """List what converts to what, or look one thing up.

    QUERY can be a file, a format, an extension, a MIME type, a category (image, audio, ...)
    or a converter name.
    """
    mode = choose_mode(
        json=as_json, quiet=False, no_color=no_color, isatty=sys.stdout.isatty(), env=os.environ
    )
    printer = Printer(mode)
    filters = Filters(source, target, group, converter)
    cat = catalog()
    selection = _select(cat, query, filters)
    if isinstance(selection, Failure):
        printer.fail(selection)
    if mode is Mode.JSON:
        click.echo(json.dumps(_json(selection, cat, bare=query is None and not filters.given())))
        return
    show(_text(selection, cat, show_all=show_all, mode=mode), mode)


def _select(cat: Catalog, query: str | None, filters: Filters) -> Selection | Failure:
    if query is not None and filters.given():
        message = "give QUERY or --from/--to/--group/--converter, not both."
        return Failure(CliCode.USAGE, message, [], [], None)
    if query is not None:
        return from_query(cat, query)
    if filters.given():
        return from_flags(cat, filters)
    trail = [] if cat.formats else ["No conversions are registered."]
    return Selection(list(cat.formats), trail=trail)


def _json(sel: Selection, cat: Catalog, *, bare: bool) -> dict[str, object]:
    m = sel.match
    query = (
        None if m is None else {"text": m.query, "via": m.via, "suggestions": list(m.suggestions)}
    )
    converters = cat.converters if bare else sel.converters
    return {
        "query": query,
        "categories": [c.model_dump(mode="json") for c in cat.categories],
        "formats": [r.model_dump(mode="json") for r in sel.rows],
        "converters": [c.model_dump(mode="json") for c in converters],
    }


def _text(
    sel: Selection, cat: Catalog, *, show_all: bool, mode: Mode
) -> list[RenderableType | str]:
    out: list[RenderableType | str] = list(sel.lead)
    if sel.rows:
        labels = {c.name: c.label for c in cat.categories}
        out.append(render_rows(sel.rows, mode, categories=labels))
    out += sel.trail
    out += [render_options(c, mode) for c in sel.converters]
    if show_all:
        shown = (
            Catalog(categories=cat.categories, formats=sel.rows, converters=[]) if sel.rows else cat
        )
        out.append(render_missing(shown, mode))
    return out
