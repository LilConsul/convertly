"""`convertly docs`: print the formats, conversions and options as Markdown."""

from pathlib import Path

import click
import rich_click

from convertly_cli.common.errors import fail
from convertly_cli.docs.render import markdown
from convertly_core.errors import InvalidInputError, OutputExistsError
from convertly_core.framework.catalog import catalog


@click.command(cls=rich_click.RichCommand)
@click.option(
    "-o",
    "--output",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write to FILE instead of stdout.",
)
@click.option("--force", is_flag=True, help="Overwrite the output file if it exists.")
def docs(output: Path | None, *, force: bool) -> None:
    """Print every format, conversion and converter option as Markdown.

    The text reflects this machine: a conversion whose tool is missing is listed as
    unavailable, with what it needs. It is always Markdown, so there is no --json.
    """
    if output is not None and output.exists() and not force:
        fail(OutputExistsError(f"{output} already exists (use --force to overwrite)"))
    text = markdown(catalog())
    if output is None:
        click.echo(text, nl=False)
    else:
        try:
            output.write_text(text, encoding="utf-8", newline="\n")
        except OSError as err:
            fail(InvalidInputError(f"cannot write {output}: {err.strerror or err}"))
