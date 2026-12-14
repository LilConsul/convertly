"""`convertly compare`: how two files differ in size and, for images, how alike they look."""

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import click
import rich_click

from convertly_cli.common.exit_codes import exit_status
from convertly_cli.common.output import Mode, choose_mode, show
from convertly_core.errors import InvalidInputError
from convertly_core.formats import FORMATS, detect_format
from convertly_core.framework.requirements import Module, check
from convertly_core.sizes import human_size, percent_text

if TYPE_CHECKING:
    from rich.console import RenderableType

_UNKNOWN = "unknown"
_NOT_IMAGES = "No similarity score: only images are compared"
_SCORE_REQUIREMENTS = (
    Module("PIL", extra="image", package="Pillow"),
    Module("numpy", extra="image"),
)


@dataclass(frozen=True, slots=True)
class Side:
    """One of the two files: where, what format and how big."""

    file: Path
    format: str
    size: int

    def json(self) -> dict[str, object]:
        return {"file": str(self.file), "format": self.format, "size": self.size}


@dataclass(frozen=True, slots=True)
class Comparison:
    """The two files side by side, with a similarity score when both are images."""

    a: Side
    b: Side
    ssim: float | None
    resized: bool
    note: str | None

    @property
    def difference_bytes(self) -> int:
        return self.b.size - self.a.size

    @property
    def difference_percent(self) -> float:
        return 100 * self.difference_bytes / self.a.size


def _side(path: Path) -> Side:
    """Describe `path`; raises InvalidInputError (also for a missing or unreadable file)."""
    try:
        size = path.stat().st_size
        if size == 0:
            raise InvalidInputError(f"{path.name} is empty")
        try:
            return Side(path, detect_format(path), size)
        except InvalidInputError:
            return Side(path, _UNKNOWN, size)  # sizes can still be compared
    except OSError as err:
        raise InvalidInputError(f"cannot read {path.name}: {err.strerror or err}") from err


def _similarity(a: Side, b: Side) -> tuple[float | None, bool, str | None]:
    """The SSIM score, whether `b` was resized, and a note saying why there is no score."""
    if not all(s.format != _UNKNOWN and FORMATS[s.format].category == "image" for s in (a, b)):
        return None, False, _NOT_IMAGES
    for req in _SCORE_REQUIREMENTS:
        if (reason := check(req)) is not None:
            return None, False, f"No similarity score: {reason}"
    from convertly_core.optimize.ssim import compare_files  # needs PIL and numpy

    try:
        result = compare_files(a.file, b.file)
    except (OSError, ValueError) as err:
        return None, False, f"No similarity score: {err}"
    return result.score, result.resized, None


def compare_two(a: Path, b: Path) -> Comparison:
    """Compare `a` and `b`; raises InvalidInputError for a file that cannot be read."""
    side_a, side_b = _side(a), _side(b)
    score, resized, note = _similarity(side_a, side_b)
    return Comparison(side_a, side_b, score, resized, note)


def _json(c: Comparison) -> dict[str, object]:
    return {
        "a": c.a.json(),
        "b": c.b.json(),
        "difference_bytes": c.difference_bytes,
        "difference_percent": c.difference_percent,
        "ssim": c.ssim,
        "resized": c.resized,
        "note": c.note,
    }


def _size_text(side: Side) -> str:
    return f"{human_size(side.size)} ({side.size} bytes)"


def _text(c: Comparison) -> list[RenderableType | str]:
    sign = "+" if c.difference_bytes > 0 else "-" if c.difference_bytes < 0 else ""
    rows = {
        "A": f"{c.a.file}  {c.a.format}, {_size_text(c.a)}",
        "B": f"{c.b.file}  {c.b.format}, {_size_text(c.b)}",
        "Difference": (
            f"{sign}{human_size(abs(c.difference_bytes))} "
            f"({percent_text(c.difference_percent)}) from A to B"
        ),
    }
    if c.ssim is not None:
        score = f"{c.ssim:.4f}"
        if c.resized:
            score += "  (B was resized to A's size)"
        rows["SSIM"] = score
    else:
        rows["SSIM"] = c.note or "-"
    width = max(map(len, rows))
    return [f"{key.ljust(width)}  {value}" for key, value in rows.items()]


@click.command(cls=rich_click.RichCommand)
@click.argument("a", type=click.Path(path_type=Path))
@click.argument("b", type=click.Path(path_type=Path))
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
@click.option("--no-color", is_flag=True, help="Print without colour or escapes.")
@click.pass_context
def compare(ctx: click.Context, a: Path, b: Path, *, as_json: bool, no_color: bool) -> None:
    """Compare two files: the size difference and, for two images, how alike they look.

    The similarity is SSIM, from 0 to 1 (1 is identical); `convertly convert --min-ssim`
    uses the same measure. When the images differ in size, B is resized to A's size first.
    An animation is scored on its worst frame; when the frame counts differ, only the first
    frame of each is compared. Files that are not both images are compared by size only.
    """
    mode = choose_mode(
        json=as_json, quiet=False, no_color=no_color, isatty=sys.stdout.isatty(), env=os.environ
    )
    try:
        result = compare_two(a, b)
    except InvalidInputError as err:
        if mode is Mode.JSON:
            click.echo(json.dumps({"error": {"code": "invalid_input", "message": str(err)}}))
        else:
            click.echo(f"{'✗' if mode is Mode.RICH else '!!'} {err}", err=True)
        ctx.exit(exit_status("invalid_input"))
    if mode is Mode.JSON:
        click.echo(json.dumps(_json(result)))
    else:
        show(_text(result), mode)
