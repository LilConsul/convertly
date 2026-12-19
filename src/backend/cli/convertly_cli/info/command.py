"""`convertly info`: the format, size and details of a file, and what it can become."""

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import click
import rich_click

from convertly_cli.common.errors import cannot_read
from convertly_cli.common.exit_codes import exit_status
from convertly_cli.common.output import Failure, Mode, choose_mode, error_body, show
from convertly_core.errors import ErrorCode, InvalidInputError
from convertly_core.formats import FORMATS, detect_format
from convertly_core.framework import catalog, registry
from convertly_core.framework.requirements import check
from convertly_core.sizes import exact_size

if TYPE_CHECKING:
    from rich.console import RenderableType


@dataclass(frozen=True, slots=True)
class Info:
    """What is known about one file: its content format, or why that could not be told."""

    file: Path
    error: str | None = None
    format: str = ""
    size: int = 0
    extension_format: str | None = None
    details: dict[str, str] = field(default_factory=dict)
    can_become: list[str] = field(default_factory=list)

    @property
    def extension_matches(self) -> bool:
        """False only when the extension names a format other than the content's."""
        saved_as = FORMATS[self.format].saved_as  # ALAC is at home in an .m4a
        return self.extension_format in (None, self.format, saved_as)


def _extension_format(path: Path) -> str | None:
    suffix = path.suffix.lower()
    return next((name for name, fmt in FORMATS.items() if suffix in fmt.extensions), None)


def _details(path: Path, fmt: str) -> dict[str, str]:
    """Details from every available converter that reads `fmt`; the first value per key wins."""
    merged: dict[str, str] = {}
    for cls in registry.classes():
        if fmt in cls.sources and all(check(req) is None for req in cls.requires):
            for key, value in cls.describe_file(path).items():
                merged.setdefault(key, value)
    return merged


def inspect(path: Path) -> Info:
    """Describe `path`; a file that is missing, unreadable, empty or unrecognised gets an error."""
    try:
        size = path.stat().st_size
        fmt = detect_format(path)
    except InvalidInputError as err:
        return Info(path, error=str(err))
    except OSError as err:
        return Info(path, error=cannot_read(path, err))
    can_become = [t.format for t in catalog.targets_for(fmt) if t.available and t.format != fmt]
    return Info(
        path,
        format=fmt,
        size=size,
        extension_format=_extension_format(path),
        details=_details(path, fmt),
        can_become=can_become,
    )


def _json(i: Info) -> dict[str, object]:
    if i.error is not None:
        failure = Failure(ErrorCode.INVALID_INPUT, i.error, [], [], None)
        return {"file": str(i.file), **error_body(failure)}
    return {
        "file": str(i.file),
        "format": i.format,
        "label": FORMATS[i.format].label,
        "category": FORMATS[i.format].category,
        "size": i.size,
        "extension_format": i.extension_format,
        "extension_matches": i.extension_matches,
        "details": i.details,
        "can_become": i.can_become,
    }


def _ascii(text: str) -> str:
    return text.replace("\u00d7", "x").replace("°", " deg")


def _text(infos: list[Info], mode: Mode) -> list[RenderableType | str]:
    rich = mode is Mode.RICH
    fix = str if rich else _ascii
    lines: list[RenderableType | str] = []
    for n, i in enumerate(infos):
        if n:
            lines.append("")
        if i.error is not None:
            lines.append(f"Error: {i.file}: {i.error}")
            continue
        fmt = FORMATS[i.format]
        rows = {
            "Format": f"{fmt.label} ({i.format}), {fmt.category}",
            "Size": exact_size(i.size),
            **i.details,
            "Can become": ", ".join(i.can_become) or "nothing on this machine",
        }
        width = max(map(len, rows))
        lines.append(str(i.file))
        lines.extend(f"  {key.ljust(width)}  {fix(value)}" for key, value in rows.items())
        if not i.extension_matches:
            lines.append(
                f"  {'⚠' if rich else '!!'} the extension says {i.extension_format}, "
                f"but the content is {i.format}"
            )
    return lines


@click.command(cls=rich_click.RichCommand)
@click.argument("files", nargs=-1, required=True, type=click.Path(path_type=Path))
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
@click.option("--no-color", is_flag=True, help="Print without colour or escapes.")
@click.pass_context
def info(ctx: click.Context, files: tuple[Path, ...], *, as_json: bool, no_color: bool) -> None:
    """Show what each FILE is, how big, its details and what it can become.

    The format comes from the content, not the extension: a warning is shown when they
    disagree. Details (dimensions, colour mode, EXIF, ...) come from the converters that are
    available on this machine. A file that is missing, empty or not recognised is reported, the
    others are still shown, and the exit status is 3.
    """
    mode = choose_mode(
        json=as_json, quiet=False, no_color=no_color, isatty=sys.stdout.isatty(), env=os.environ
    )
    infos = [inspect(f) for f in files]
    if mode is Mode.JSON:
        rows = [_json(i) for i in infos]
        click.echo(json.dumps(rows[0] if len(rows) == 1 else rows))
    else:
        show(_text(infos, mode), mode)
    if any(i.error is not None for i in infos):
        ctx.exit(exit_status(ErrorCode.INVALID_INPUT))
