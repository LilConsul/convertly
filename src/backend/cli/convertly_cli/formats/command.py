"""`convertly formats`: list conversions or describe a converter's options."""

import click
import rich_click

from convertly_cli.common.errors import fail
from convertly_core.errors import ConvertlyError
from convertly_core.framework import registry
from convertly_core.framework.options import kebab


@click.command(cls=rich_click.RichCommand)
@click.argument("name", required=False)
@click.option("--all", "show_all", is_flag=True, help="Also list conversions missing tools.")
def formats(name: str | None, *, show_all: bool) -> None:
    """List supported conversions, or the options of converter NAME."""
    if name is not None:
        try:
            schema = registry.describe(name)
        except ConvertlyError as err:
            fail(err)
        for field, spec in schema.get("properties", {}).items():
            title, about = spec.get("title", field), spec.get("description", "")
            click.echo(f"--{kebab(field)}  {title}: {about}")
        return
    for c in registry.supported():
        click.echo(f"{c.source} -> {c.target}  ({c.converter})")
    if show_all:
        for u in registry.unavailable():
            click.echo(f"{u.source} -> {u.target}  ({u.converter}, unavailable: {u.reason})")
