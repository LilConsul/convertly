"""`convertly` command. Knows nothing about formats: unknown --flags go to the core as options."""

import sys
from pathlib import Path
from typing import NoReturn

import click

from convertly_core import __version__
from convertly_core.engine.conversion import convert as core_convert
from convertly_core.errors import ConvertlyError, InvalidOptionsError
from convertly_core.framework import registry
from convertly_core.framework.options import kebab

EXIT_CODES: dict[str, int] = {
    "error": 1,
    "unsupported": 2,
    "invalid_options": 2,
    "invalid_input": 3,
    "input_too_large": 3,
    "output_exists": 3,
    "missing_tool": 5,
    "conversion_failed": 6,
    "timeout": 6,
    "cancelled": 130,  # the CLI never cancels a conversion; as for an interrupt (128 + SIGINT)
}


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


def _fail(err: ConvertlyError) -> NoReturn:
    click.echo(f"error: {err}", err=True)
    if isinstance(err, InvalidOptionsError):
        for e in err.errors:
            loc = kebab("-".join(str(p) for p in e["loc"]))
            click.echo(f"  --{loc}: {e['msg']}", err=True)
    sys.exit(EXIT_CODES.get(err.code, 1))


@click.group(help="Convertly: a simple way of converting files.")
def cli() -> None:
    """Convertly command group."""


@cli.command()
def version() -> None:
    """Show the convertly version."""
    click.echo(__version__)


@cli.command()
@click.argument("name", required=False)
@click.option("--all", "show_all", is_flag=True, help="Also list conversions missing tools.")
def formats(name: str | None, *, show_all: bool) -> None:
    """List supported conversions, or the options of converter NAME."""
    if name is not None:
        try:
            schema = registry.describe(name)
        except ConvertlyError as err:
            _fail(err)
        for field, spec in schema.get("properties", {}).items():
            title, about = spec.get("title", field), spec.get("description", "")
            click.echo(f"--{kebab(field)}  {title}: {about}")
        return
    for c in registry.supported():
        click.echo(f"{c.source} -> {c.target}  ({c.converter})")
    if show_all:
        for u in registry.unavailable():
            click.echo(f"{u.source} -> {u.target}  ({u.converter}, unavailable: {u.reason})")


@cli.command(context_settings={"ignore_unknown_options": True, "allow_extra_args": True})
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
        _fail(err)
    click.echo(result.summary())
