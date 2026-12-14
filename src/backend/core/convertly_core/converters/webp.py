"""WebP output with a search: the smallest WebP that still looks like the original."""

from typing import TYPE_CHECKING, Any, Literal, Self, override

from pydantic import MISSING, ByteSize, model_validator

from convertly_core.converters.raster import RasterConverter, colour_space, fit_mode
from convertly_core.core_settings import core_settings
from convertly_core.framework import Module, register
from convertly_core.framework.models import ConverterOutput, WebpReport
from convertly_core.framework.options import Ssim  # noqa: TC001 - Pydantic reads the annotation at runtime

if TYPE_CHECKING:
    from pathlib import Path

_UNKNOWN_DURATION_MS = 100  # the per-frame fallback `ImageConverter` uses too
_MAX_WEBP_LOOP = 65535  # WebP stores the play count in 16 bits
# Animated sources. TIFF pages are pages, not frames: a TIFF gives its first, like TIFF to PNG.
_ANIMATED_SOURCES = frozenset({"GIF", "WEBP", "PNG"})
_FIRST_STEP, _STEP_SHARE, _LAST_SEARCH_STEP = 0.2, 0.08, 0.9


@register
class WebpConverter(RasterConverter):
    """Convert to WebP, searching for the smallest file that still looks the same.

    Tries lossy qualities (and lossless) and keeps the smallest result whose SSIM against the
    original is at least `min_ssim`, or, with `target_size`, the best quality that fits.
    Keeps animation (every frame of a GIF, WebP or APNG, its timing and the loop count) and
    transparency; a multi-page TIFF gives its first page.
    """

    name = "webp"
    label = "WebP"
    sources = frozenset({"png", "jpg", "gif", "bmp", "tiff", "webp"})
    targets = frozenset({"webp"})
    requires = (
        Module("PIL", extra="image", package="Pillow"),
        Module("numpy", extra="image"),
    )

    mode: Literal["auto", "lossy", "lossless"] = "auto"
    """auto tries lossy and lossless and keeps the smaller; lossy and lossless force one."""
    min_ssim: Ssim | MISSING = MISSING
    """Lowest similarity to the original the result may have. Default: CONVERTLY_DEFAULT_MIN_SSIM (0.97)."""
    target_size: ByteSize | MISSING = MISSING
    """Largest size the result may have (e.g. 200kB); picks the best quality that fits."""

    @model_validator(mode="after")
    def _target_size_excludes(self) -> Self:
        if self.target_size is not MISSING:
            if self.mode == "lossless":
                raise ValueError("mode lossless cannot be combined with target_size")
            if self.min_ssim is not MISSING:
                raise ValueError("min_ssim cannot be combined with target_size")
        return self

    @override
    def _convert(self, src: Path, target: str, work_dir: Path) -> ConverterOutput:
        from convertly_core.optimize.webp import Animation, optimize

        frames, info, source_mode = self._read(src, all_frames=True, frames_from=_ANIMATED_SOURCES)
        durations: list[int | None] = [*info["durations"]]
        if any(d is not None for d in durations):
            durations = [_UNKNOWN_DURATION_MS if d is None else d for d in durations]
        webp_frames = [self._rgb_or_rgba(f) for f in frames]
        extra: dict[str, Any] = {}
        # The colour profile is colour data: keep it unless the pixels moved to another space.
        if info.get("icc_profile") and colour_space(source_mode) == "rgb":
            extra["icc_profile"] = info["icc_profile"]
        if not self.strip_metadata and info.get("exif"):
            extra["exif"] = info["exif"]
        anim = Animation(
            frames=webp_frames,
            durations=durations,
            loop=_webp_loop(info, len(webp_frames)),
            extra=extra,
        )

        steps = 0

        def on_step(label: str) -> None:
            nonlocal steps
            steps += 1
            fraction = (
                _LAST_SEARCH_STEP + 0.05
                if label == "final"
                else min(_LAST_SEARCH_STEP, _FIRST_STEP + _STEP_SHARE * steps)
            )
            self.report_progress(fraction, "encode")

        best = optimize(
            anim,
            mode=self.mode,
            min_ssim=core_settings.default_min_ssim if self.min_ssim is MISSING else self.min_ssim,
            target_size=None if self.target_size is MISSING else int(self.target_size),
            on_step=on_step,
        )
        out = work_dir / f"{src.stem}.webp"
        out.write_bytes(best.data)
        report = WebpReport(
            original_size=src.stat().st_size,
            new_size=len(best.data),
            mode=best.mode,
            quality=MISSING if best.quality is None else best.quality,
            ssim=best.ssim,
        )
        return ConverterOutput(files=[out], report=report)

    def _rgb_or_rgba(self, frame: Any) -> Any:
        return webp_frame(self._resized(frame))


def webp_frame(frame: Any) -> Any:
    """A frame WebP can store: RGBA when it has transparency (a palette's too), else RGB."""
    frame = fit_mode(frame, "webp")
    has_alpha = "A" in frame.getbands() or "transparency" in frame.info
    return frame.convert("RGBA" if has_alpha else "RGB")


def _webp_loop(info: dict[Any, Any], frame_count: int) -> int | None:
    """The WebP loop count (total plays, 0 = forever) that matches the source's looping.

    A GIF counts repeats after the first play (loop=3 plays four times) and no loop extension
    means play once; WebP and APNG count total plays. A count WebP cannot store is clamped.
    """
    if frame_count < 2:  # noqa: PLR2004 - a still image does not loop
        return None
    loop = None if (raw := info.get("loop")) is None else int(raw)
    if info.get("format") == "GIF":
        if loop is None:
            return 1
        loop = loop + 1 if loop > 0 else 0
    return None if loop is None else min(loop, _MAX_WEBP_LOOP)
