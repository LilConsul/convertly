import typer

from convertly_core import __version__, registry

app = typer.Typer(help="Convertly: a simple way of converting files.", no_args_is_help=True)


@app.command()
def version() -> None:
    """Show the convertly version."""
    typer.echo(__version__)


@app.command()
def formats() -> None:
    """List supported conversions."""
    pairs = registry.supported()
    if not pairs:
        typer.echo("No converters registered yet.")
    for source, target in pairs:
        typer.echo(f"{source} -> {target}")
