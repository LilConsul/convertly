"""`convertly convert`: convert one file. Unknown --flags go to the core as options."""

from pathlib import Path

import click
import rich_click

from convertly_cli.errors import fail
from convertly_core.engine.conversion import convert as core_convert
from convertly_core.errors import ConvertlyError


def parse_extra(args: list[str]) -> dict[str, str]:
    """['--min-ssim', '0.9', '--x=1', '--flag'] -> {'min-ssim': '0.9', 'x': '1', 'flag': 'true'}."""
    options: dict[str, str] = {}
    i = 0
    while i < len(args):
        token = args[i]
        if not token.startswith("--"):
            raise click.UsageError(f"Unexpected argument: {token}")
        key, eq, value = token[2:].partition("=")
        if not eq:
            nxt = args[i + 1] if i + 1 < len(args) else None
            if nxt is None or nxt.startswith("--"):
                value = "true"
            else:
                value = nxt
                i += 1
        options[key] = value
        i += 1
    return options


@click.command(
    cls=rich_click.RichCommand,
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
)
@click.argument("src", type=click.Path(path_type=Path))
@click.option("--to", "-t", "target", required=True, help="Target format, e.g. jpg.")
@click.option("--output-dir", "-o", type=click.Path(path_type=Path), help="Where to write.")
@click.option("--overwrite", is_flag=True, help="Replace an existing output file.")
@click.pass_context
def convert(
    ctx: click.Context, *, src: Path, target: str, output_dir: Path | None, overwrite: bool
) -> None:
    """Convert SRC to another format. Extra --flags are converter options (see `formats NAME`)."""
    options = parse_extra(ctx.args)
    try:
        result = core_convert(
            src,
            target,
            options,
            out_dir=output_dir,
            overwrite=overwrite,
            options_are_strings=True,
        )
    except ConvertlyError as err:
        fail(err)
    click.echo(result.summary())
