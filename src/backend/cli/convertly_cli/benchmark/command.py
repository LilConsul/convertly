"""`convertly benchmark`: how much smaller the WebP optimizer is than one fixed quality."""

import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import click
import rich_click

from convertly_cli.common.output import Failure, Mode, Printer, choose_mode, show
from convertly_core.core_settings import core_settings
from convertly_core.errors import InvalidInputError
from convertly_core.formats import FORMATS, detect_format
from convertly_core.framework.requirements import Module, check
from convertly_core.sizes import human_size

if TYPE_CHECKING:
    from PIL import Image
    from rich.console import RenderableType

    from convertly_core.optimize.benchmark import BenchmarkResult

_REQUIREMENTS = (
    Module("PIL", extra="image", package="Pillow"),
    Module("numpy", extra="image"),
)
_HEADERS = ("image", "original", "ours", "mode", "fixed", "ours SSIM", "fixed SSIM")


def _is_image(path: Path) -> bool:
    try:
        return FORMATS[detect_format(path)].category == "image"
    except InvalidInputError, OSError:
        return False


def _candidates(paths: tuple[Path, ...]) -> list[Path]:
    """The files named, and the direct children (sorted) of every folder named."""
    out: list[Path] = []
    for path in paths:
        if path.is_dir():
            out.extend(sorted(p for p in path.iterdir() if p.is_file()))
        elif path.is_file():
            out.append(path)
        else:
            raise InvalidInputError(f"cannot read {path.name}: no such file or folder")
    return out


def load_images(paths: tuple[Path, ...]) -> tuple[list[tuple[str, Image.Image]], list[str]]:
    """The images found in `paths` (first frame of each) and the names of the files skipped.

    Raises:
        InvalidInputError: No images, a path that does not exist, or an image with more pixels
            than `CONVERTLY_MAX_IMAGE_PIXELS`.
    """
    from PIL import Image, ImageOps

    from convertly_core.optimize.ssim import open_image

    images: list[tuple[str, Image.Image]] = []
    skipped: list[str] = []
    for path in _candidates(paths):
        if not _is_image(path):
            skipped.append(path.name)
            continue
        try:
            with open_image(path) as opened:
                image = ImageOps.exif_transpose(opened)
                image.load()
        except Image.DecompressionBombError as err:
            raise InvalidInputError(str(err)) from None
        except OSError, ValueError:
            skipped.append(path.name)
        else:
            images.append((path.name, image))
    if not images:
        raise InvalidInputError("no images to benchmark")
    return images, skipped


def headline(result: BenchmarkResult, *, ascii_only: bool) -> str:
    """The one-line result; it claims the same SSIM only when the baseline reached it."""
    ssim = f"{'>=' if ascii_only else '≥'} {result.min_ssim:g}"
    saved = result.saved_percent
    change = f"{abs(saved):g}% {'larger' if saved < 0 else 'smaller'}"
    if not result.baseline_passes:
        return (
            f"{change} than the fixed quality {result.baseline_quality}, which misses SSIM {ssim} "
            f"on {result.baseline_misses} of {len(result.images)} images"
        )
    return (
        f"{change} than a fixed quality ({result.baseline_quality}) "
        f"at the same guaranteed SSIM {ssim}"
    )


def _row(s: object) -> list[str]:
    from convertly_core.optimize.benchmark import ImageScore

    assert isinstance(s, ImageScore)  # noqa: S101 - narrows the type
    mode = s.ours_mode if s.ours_quality is None else f"{s.ours_mode} q{s.ours_quality}"
    return [
        s.name,
        human_size(s.original_size),
        human_size(s.ours_size),
        mode,
        human_size(s.baseline_size),
        f"{s.ours_ssim:.4f}",
        f"{s.baseline_ssim:.4f}",
    ]


def _table(result: BenchmarkResult) -> list[str]:
    rows = [list(_HEADERS), *(_row(s) for s in result.images)]
    rows.append(
        ["total", "", human_size(result.ours_total), "", human_size(result.baseline_total), "", ""]
    )
    widths = [max(len(r[i]) for r in rows) for i in range(len(_HEADERS))]
    return [
        "  ".join(cell.ljust(w) for cell, w in zip(r, widths, strict=True)).rstrip() for r in rows
    ]


def _json(result: BenchmarkResult, skipped: list[str]) -> dict[str, object]:
    return {
        "min_ssim": result.min_ssim,
        "baseline_quality": result.baseline_quality,
        "baseline_passes": result.baseline_passes,
        "saved_percent": result.saved_percent,
        "ours_total": result.ours_total,
        "baseline_total": result.baseline_total,
        "images": [
            {
                "name": s.name,
                "original_size": s.original_size,
                "ours_size": s.ours_size,
                "ours_mode": s.ours_mode,
                "ours_quality": s.ours_quality,
                "ours_ssim": s.ours_ssim,
                "baseline_size": s.baseline_size,
                "baseline_ssim": s.baseline_ssim,
            }
            for s in result.images
        ],
        "skipped": skipped,
    }


@click.command(cls=rich_click.RichCommand)
@click.argument("paths", nargs=-1, type=click.Path(path_type=Path))
@click.option(
    "--min-ssim",
    type=click.FloatRange(0.5, 1.0),
    default=None,
    help="The SSIM every image must reach (default: the configured default, 0.97).",
)
@click.option("--json", "as_json", is_flag=True, help="Print the result as JSON on stdout.")
@click.option("--no-color", is_flag=True, help="Print without colour or escapes.")
def benchmark(
    paths: tuple[Path, ...],
    min_ssim: float | None,
    *,
    as_json: bool,
    no_color: bool,
) -> None:
    """Measure how much smaller the WebP optimizer is than one fixed quality.

    Without PATHS it uses six built-in 512x512 images. Give files, or folders (their direct
    image children), to measure your own; other files are skipped with a note. Every image is
    optimized to at least --min-ssim, then compared with the lowest single quality at which
    all of them reach the same SSIM.
    """
    mode = choose_mode(
        json=as_json, quiet=False, no_color=no_color, isatty=sys.stdout.isatty(), env=os.environ
    )
    printer = Printer(mode)
    for req in _REQUIREMENTS:
        if (reason := check(req)) is not None:
            printer.fail(Failure("missing_tool", f"benchmark needs {reason}", [], [], None))
    from convertly_core.optimize.benchmark import run_benchmark, sample_images

    skipped: list[str] = []
    try:
        if paths:
            images, skipped = load_images(paths)
        else:
            images = sample_images()
    except InvalidInputError as err:
        printer.fail(Failure(err.code, str(err), [], [], None))
    target = core_settings.default_min_ssim if min_ssim is None else min_ssim

    def progress(name: str) -> None:
        if mode is Mode.RICH:
            click.echo(f"… {name}", err=True)

    result = run_benchmark(images, min_ssim=target, on_image=progress)
    if mode is Mode.JSON:
        click.echo(json.dumps(_json(result, skipped)))
        return
    for name in skipped:
        click.echo(f"{'!' if mode is Mode.RICH else '!!'} skipped {name}: not an image", err=True)
    lines: list[RenderableType | str] = [
        *_table(result),
        "",
        headline(result, ascii_only=mode is not Mode.RICH),
    ]
    show(lines, mode)
