"""Video to video and to animated images, and GIF to video, with ffmpeg."""

from typing import TYPE_CHECKING, Annotated, Final, Literal, override

from pydantic import Field

from convertly_core.converters.media.base import VIDEO_SOURCES, MediaConverter
from convertly_core.converters.media.sound import AUDIO_MAP, encode_audio
from convertly_core.core_settings import core_settings
from convertly_core.errors import InvalidInputError
from convertly_core.framework import register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import Bitrate, OptionGroup, Resizable, Timestamp, only_for

if TYPE_CHECKING:
    from pathlib import Path

type Preset = Literal["fast", "medium", "slow"]

_CRF_TARGETS: Final = ("mp4", "mov", "mkv", "webm")
_CONTAINERS: Final = (*_CRF_TARGETS, "avi")
_VIDEO_MAP: Final = ("-map", "0:V:0")  # capital V: a cover picture is not the video

_X264_PRESETS: Final[dict[Preset, str]] = {"fast": "veryfast", "medium": "medium", "slow": "slow"}
_VP9_SPEEDS: Final[dict[Preset, str]] = {"fast": "5", "medium": "3", "slow": "1"}
_X264_CRF: Final = 23
_VP9_CRF: Final = 32
# Frames x264 keeps to plan ahead (40 and more by default). At 4K each takes 12 MB or more, so under a
# memory limit it keeps fewer; "fast" keeps only 10 anyway.
_LIMITED_LOOKAHEAD: Final = ("-rc-lookahead", "20")

_MUXERS: Final = {"mkv": "matroska"}  # the others share the format's name
_AUDIO: Final = {"mp4": "aac", "mov": "aac", "mkv": "aac", "webm": "libopus", "avi": "libmp3lame"}
_AUDIO_KBITS: Final = {"aac": 160, "libopus": 128, "libmp3lame": 192}

# Animated images grow fast, so without options they get fewer frames and a smaller picture.
_GIF_FPS: Final = 12
_GIF_WIDTH: Final = 480
_WEBP_FPS: Final = 15
_WEBP_WIDTH: Final = 640
_PALETTE_SHARE: Final = 0.4  # of the progress: the first of the two runs of a gif


class VideoOptions(OptionGroup):
    """The options that both converters to video have."""

    crf: Annotated[int, Field(ge=0, le=51)] | None = Field(
        None, json_schema_extra=only_for(*_CRF_TARGETS)
    )
    """Quality, from 0 (best, largest file) to 51. The default is 23, and 32 for webm."""

    preset: Preset = Field("medium", json_schema_extra=only_for(*_CRF_TARGETS))
    """Encoding speed: slow makes smaller files, fast larger ones."""

    fps: Annotated[float, Field(gt=0, le=120)] | None = None
    """Frames per second. By default as in the input, but 12 for gif and 15 for webp."""


class _VideoEncoder(MediaConverter, VideoOptions, Resizable):
    """The encoder arguments shared by `video` and `animation`. Not registered itself."""

    def _filters(self, *, fps: float | None = None, width: int | None = None) -> str:
        """The frame rate and size filters; `fps` and `width` apply without those options."""
        filters: list[str] = []
        if (rate := self.fps or fps) is not None:
            filters.append(f"fps={rate:g}")
        if width is not None:  # an image has square pixels, a video may not
            filters.append("scale='trunc(iw*sar)':ih,setsar=1")
        if self.resize is not None:
            box = f"'min({self.resize[0]},iw)':'min({self.resize[1]},ih)'"
            filters.append(f"scale={box}:force_original_aspect_ratio=decrease:force_divisible_by=2")
        elif width is not None:
            filters.append(f"scale='min({width},iw)':-2")
        else:  # the encoders refuse odd sizes
            filters.append("scale='max(2,trunc(iw/2)*2)':'max(2,trunc(ih/2)*2)'")
        return ",".join(filters)

    def _video_args(self, target: str) -> tuple[str, ...]:
        """Everything about the picture and the container of a video `target`."""
        match target:
            case "webm":
                codec = (
                    *(
                        "-c:v",
                        "libvpx-vp9",
                        "-crf",
                        str(_VP9_CRF if self.crf is None else self.crf),
                    ),
                    *("-b:v", "0", "-row-mt", "1", "-deadline", "good"),
                    *("-cpu-used", _VP9_SPEEDS[self.preset]),
                )
            case "avi":
                codec = ("-c:v", "mpeg4", "-q:v", "4")
            case _:
                codec = (
                    *("-c:v", "libx264", "-crf", str(_X264_CRF if self.crf is None else self.crf)),
                    *("-preset", _X264_PRESETS[self.preset]),
                )
                if core_settings.tool_memory_limit is not None and self.preset != "fast":
                    codec += _LIMITED_LOOKAHEAD
        muxer = ("-f", _MUXERS.get(target, target))
        if target in ("mp4", "mov"):
            muxer += ("-movflags", "+faststart")  # playable while it still downloads
        return *_VIDEO_MAP, "-vf", self._filters(), *codec, "-pix_fmt", "yuv420p", *muxer


@register
class VideoConverter(_VideoEncoder):
    """Convert video to another container, or to an animated GIF or WebP, with ffmpeg.

    The first video and the first audio stream are used; subtitles are left out.
    """

    name = "video"
    sources = VIDEO_SOURCES
    targets = frozenset({*_CONTAINERS, "gif", "webp"})

    start: Timestamp | None = None
    """Where to begin: seconds, or a time such as 1:30."""

    duration: Annotated[Timestamp, Field(gt=0)] | None = None
    """How much to convert: seconds, or a time such as 1:30. By default up to the end."""

    mute: bool = Field(default=False, json_schema_extra=only_for(*_CONTAINERS))
    """Leave the sound out."""

    audio_bitrate: Bitrate | None = Field(None, json_schema_extra=only_for(*_CONTAINERS))
    """Audio bitrate in kbit/s, such as 192k. The default depends on the format."""

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        info = self._probe(src)
        if not info.has_video:
            raise InvalidInputError(f"{src.name} has no video")
        out = work_dir / f"{src.stem}.{target}"

        def encode(
            to: Path, *args: str, extra: tuple[Path, ...] = (), span: tuple[float, float] = (0, 1)
        ) -> None:
            self._encode(
                src,
                to,
                args,
                info=info,
                start=self.start,
                duration=self.duration,
                extra_inputs=extra,
                span=span,
            )

        match target:
            case "gif":  # one run to choose the 256 colours, one to draw with them
                palette = work_dir / "palette.png"
                filters = self._filters(fps=_GIF_FPS, width=_GIF_WIDTH)
                encode(
                    palette,
                    *(*_VIDEO_MAP, "-vf", f"{filters},palettegen"),
                    *("-frames:v", "1", "-update", "1", "-f", "image2"),
                    span=(0, _PALETTE_SHARE),
                )
                encode(
                    out,
                    *("-filter_complex", f"[0:V:0]{filters}[v];[v][1:v]paletteuse"),
                    *("-loop", "0", "-f", "gif"),
                    extra=(palette,),
                    span=(_PALETTE_SHARE, 1),
                )
            case "webp":
                encode(
                    out,
                    *(*_VIDEO_MAP, "-vf", self._filters(fps=_WEBP_FPS, width=_WEBP_WIDTH)),
                    *("-c:v", "libwebp_anim", "-quality", "75", "-loop", "0", "-f", "webp"),
                )
            case _:
                encode(out, *self._video_args(target), *self._audio_args(target))
        return ConverterOutput(files=[out])

    def _audio_args(self, target: str) -> tuple[str, ...]:
        if self.mute:
            return ()
        encoder = _AUDIO[target]
        kbits = self.audio_bitrate or _AUDIO_KBITS[encoder]
        return *AUDIO_MAP, *encode_audio(encoder, kbits)


@register
class AnimationConverter(_VideoEncoder):
    """Convert an animated GIF to video, which is much smaller, with ffmpeg."""

    name = "animation"
    sources = frozenset({"gif"})
    targets = frozenset(_CONTAINERS)

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        info = self._probe(src)
        out = work_dir / f"{src.stem}.{target}"
        self._encode(src, out, self._video_args(target), info=info)
        return ConverterOutput(files=[out])
