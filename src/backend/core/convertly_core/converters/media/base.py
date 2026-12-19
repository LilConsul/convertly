"""What the converters that run ffmpeg share: probing, limits, progress, errors.

The input is untrusted. Its demuxer is forced from the format convertly detected and only local
files may be opened, so a playlist that poses as a video cannot read other files or the network.
"""

import os
import re
from abc import ABC
from typing import TYPE_CHECKING, Final

from convertly_core.converters.media.probe import parse_probe
from convertly_core.core_settings import core_settings
from convertly_core.errors import (
    ConversionFailedError,
    InputTooLargeError,
    InvalidInputError,
    MissingToolError,
)
from convertly_core.formats import detect_format
from convertly_core.framework import Converter
from convertly_core.framework.process import run_tool
from convertly_core.framework.requirements import Program

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from convertly_core.converters.media.probe import MediaInfo

FFMPEG: Final = Program("ffmpeg", version_args=("-version",), managed=True)

VIDEO_SOURCES: Final = frozenset(
    {"mp4", "mov", "m4v", "mkv", "webm", "avi", "flv", "wmv", "mpeg", "ts", "3gp", "ogv"}
)

AUDIO_SOURCES: Final = frozenset(
    {
        *("mp3", "wav", "flac", "ogg", "opus", "aac", "m4a", "alac"),
        *("aiff", "wma", "amr", "ape", "mka", "ac3"),
    }
)

# The demuxer of each format; the others share the format's name.
_DEMUXERS: Final = {
    "mp4": "mov",
    "m4v": "mov",
    "3gp": "mov",
    "mkv": "matroska",
    "webm": "matroska",
    "wmv": "asf",
    "ts": "mpegts",
    "ogv": "ogg",
    "opus": "ogg",
    "m4a": "mov",
    "alac": "mov",
    "mka": "matroska",
    "wma": "asf",
}

# Every thread reserves address space, so a memory limit needs a cap on them.
_MAX_LIMITED_THREADS: Final = 4
_SLACK_SECONDS: Final = 1.0  # a container may end a little after its streams
_MICROSECONDS: Final = 1_000_000
COVER_SHARE: Final = 0.95  # of the progress: what is done when only the cover is missing

_EXITED = re.compile(r"exited with code -?\d+: (.*)\Z", re.DOTALL)
_NO_ENCODER = re.compile(r"Unknown encoder '([\w-]+)'")
_LOG_PREFIX = re.compile(r"^(?:\[[^\]]* @ [^\]]*\] )+")
# ffmpeg's closing lines say only that it failed, not why.
_GENERIC = ("Conversion failed!", "Error opening output file", "Error opening input file")


def _seconds(value: float) -> str:
    return f"{round(value, 1):g} s"


class MediaConverter(Converter, ABC):
    """Base of the converters that run ffmpeg. Not registered itself.

    A subclass calls `_probe`, then `_encode` once or more with the arguments that choose the
    streams, the encoders and the muxer.
    """

    requires = (FFMPEG,)
    queue = "slow"

    strip_metadata: bool = True
    """Remove metadata such as the title, the camera and GPS coordinates."""

    def _probe(self, src: Path) -> MediaInfo:
        """Read the length and the streams of `src`.

        Raises:
            InvalidInputError: ffmpeg finds nothing to play in it.
        """
        self.report_progress(0.0, "probe")
        args = [_ffmpeg(), "-hide_banner", "-nostdin", *_input(src)]
        unreadable = InvalidInputError(f"{src.name} is not a readable media file")
        try:
            # Without an output ffmpeg always exits with 1, after it described the input.
            done = run_tool(args, ok_codes=(0, 1))
        except ConversionFailedError as err:
            if _EXITED.search(str(err)) is None:
                raise
            raise unreadable from None
        info = parse_probe(done.stderr.decode(errors="replace"))
        if not (info.has_video or info.has_audio):
            raise unreadable
        return info

    def _encode(  # noqa: PLR0913 - everything after `args` is keyword-only
        self,
        src: Path,
        out: Path,
        args: Sequence[str],
        *,
        info: MediaInfo,
        start: float | None = None,
        duration: float | None = None,
        extra_inputs: Sequence[Path] = (),
        span: tuple[float, float] = (0.0, 1.0),
        picture: bool = True,
    ) -> None:
        """Run ffmpeg once, from `src` to `out`.

        Args:
            src: The input file.
            out: The file to write.
            args: Output arguments: maps, filters, encoders and the muxer.
            info: What `_probe` said about `src`.
            start: Where to begin in `src`, in seconds.
            duration: How many seconds of it to read.
            extra_inputs: PNG files that follow `src` as inputs 1, 2, ...
            span: The part of the whole conversion's progress this run covers.
            picture: The output is a picture, with or without sound; False for sound alone.

        Raises:
            InvalidInputError: `start` is past the end of the file, or of its picture or sound.
            InputTooLargeError: The part to convert is longer than `max_media_seconds`.
            MissingToolError: This ffmpeg lacks an encoder that `args` name.
            ConversionFailedError: ffmpeg failed.
        """
        length = _length(src.name, info, start, duration)
        # Never cut at the length the file states, which may be wrong. Without a duration, read
        # just past the limit at most: the reader below then reports it.
        limit = core_settings.max_media_seconds + 2 * _SLACK_SECONDS
        threads = _threads()
        timeout = core_settings.media_timeout_seconds
        command = [
            _ffmpeg(),
            *("-hide_banner", "-nostdin", "-nostats", "-y", "-loglevel", "error"),
            *("-progress", "pipe:1", "-stats_period", "0.25"),
            *(() if start is None else ("-ss", f"{start:.3f}")),
            *("-t", f"{limit if duration is None else duration:.3f}"),
            *_input(src, threads=threads),
            *(arg for extra in extra_inputs for arg in ("-f", "png_pipe", "-i", _url(extra))),
            *args,
            *self._metadata_args(),
            *("-threads", str(threads), _url(out)),
        ]
        report = self._reader(src.name, length=length, span=span)
        wrote = False

        def on_line(line: str) -> None:
            nonlocal wrote
            wrote = wrote or _shows_output(line, picture=picture)
            report(line)

        # The length may be unknown, and the picture may end before the sound: then ffmpeg reads
        # nothing from `start` on and still ends well, with an empty file.
        what = "picture" if picture else "sound"
        since = "" if start is None else f" from {_seconds(start)} on"
        empty = InvalidInputError(f"{src.name} has no {what}{since}")
        self.report_progress(span[0], "encode")
        try:
            run_tool(
                command,
                timeout=timeout,
                cpu_seconds=timeout * threads,
                on_line=on_line,
            )
        except ConversionFailedError as err:
            # Some encoders fail when they get nothing, with a message about something else.
            if not wrote and picture and start is not None and not _has_picture(src, start):
                raise empty from None
            raise _failure(err, src, out) from None
        if not wrote:
            raise empty
        self.report_progress(span[1], "encode")

    def _attach_cover(
        self, sound: Path, src: Path, out: Path, *, cover: int, args: Sequence[str]
    ) -> None:
        """Write `sound` to `out` with the picture in stream `cover` of `src`, encoding nothing.

        A run of its own: next to a cover, ffmpeg 7 tells no time, so `_encode` could not check
        the length or report progress.

        Args:
            sound: An audio file from `_encode`, with its tags.
            src: The file that has the cover.
            out: The file to write.
            cover: The index of the cover's stream.
            args: Output arguments: the muxer and its options.

        Raises:
            ConversionFailedError: ffmpeg failed.
        """
        self.report_progress(COVER_SHARE, "cover")
        command = [
            _ffmpeg(),
            *("-hide_banner", "-nostdin", "-nostats", "-y", "-loglevel", "error"),
            *_input(sound),
            *_input(src),
            *("-map", "0:a:0", "-map", f"1:{cover}", "-c", "copy"),
            *("-disposition:v", "attached_pic", *args, _url(out)),
        ]
        try:
            run_tool(command, timeout=core_settings.media_timeout_seconds)
        except ConversionFailedError as err:
            raise _failure(err, src, out) from None

    def _metadata_args(self) -> tuple[str, ...]:
        if self.strip_metadata:
            return ("-map_metadata", "-1", "-map_chapters", "-1")
        return ("-map_metadata", "0")

    def _reader(
        self, name: str, *, length: float | None, span: tuple[float, float]
    ) -> Callable[[str], None]:
        """A reader of ffmpeg's `-progress` lines: reports progress and enforces the length limit."""
        low, high = span
        limit = core_settings.max_media_seconds
        done = 0.0

        def on_line(line: str) -> None:
            nonlocal done
            key, _, value = line.partition("=")
            if key != "out_time_us" or not value.isdecimal():  # "N/A" until the first frame
                return
            seconds = int(value) / _MICROSECONDS
            if seconds > limit + _SLACK_SECONDS:
                raise _too_long(name, None)
            if length is not None and length > 0:
                done = max(done, min(seconds / length, 1.0))
            self.report_progress(low + (high - low) * done, "encode")

        return on_line


def _shows_output(line: str, *, picture: bool) -> bool:
    """Whether this `-progress` line says that a frame, or any sound, was encoded."""
    key, _, value = line.partition("=")
    return (
        key == ("frame" if picture else "out_time_us")
        and value.strip().isdecimal()
        and int(value) > 0
    )


def _has_picture(src: Path, start: float) -> bool:
    """Whether a frame can be read from `start` on; True when that cannot be told."""
    seen = False

    def on_line(line: str) -> None:
        nonlocal seen
        seen = seen or _shows_output(line, picture=True)

    command = [
        _ffmpeg(),
        *("-hide_banner", "-nostdin", "-nostats", "-loglevel", "error", "-progress", "pipe:1"),
        *("-ss", f"{start:.3f}", *_input(src, threads=_threads())),
        *("-map", "0:V:0", "-frames:v", "1", "-f", "null", "-"),
    ]
    try:
        run_tool(command, on_line=on_line)
    except ConversionFailedError:
        return True
    return seen


def _ffmpeg() -> str:
    found = FFMPEG.locate()
    if found is None:  # removed since `run` checked
        raise MissingToolError("ffmpeg was not found")
    return str(found.path)


def _url(path: Path) -> str:
    """`path` for ffmpeg: absolute, so a name is never an option, and never another protocol."""
    return f"file:{path.absolute()}"


def _input(src: Path, *, threads: int | None = None) -> list[str]:
    source = detect_format(src, check_text=False)
    args = ["-protocol_whitelist", "file,pipe", "-f", _DEMUXERS.get(source, source)]
    if threads is not None:
        args += ["-threads", str(threads)]
    return [*args, "-i", _url(src)]


def _threads() -> int:
    cores = os.process_cpu_count() or 1
    return cores if core_settings.tool_memory_limit is None else min(cores, _MAX_LIMITED_THREADS)


def _too_long(name: str, length: float | None) -> InputTooLargeError:
    what = "is too long" if length is None else f"would give {_seconds(length)} of media"
    limit = _seconds(core_settings.max_media_seconds)
    return InputTooLargeError(
        f"{name} {what}; the limit is {limit}. Convert a part of it with start and duration"
    )


def _length(
    name: str, info: MediaInfo, start: float | None, duration: float | None
) -> float | None:
    """How many seconds a run reads, or None when nobody knows; checked against the limit."""
    length = duration
    if info.duration is not None:
        if start is not None and start >= info.duration:
            raise InvalidInputError(
                f"start is {_seconds(start)}, but the file is {_seconds(info.duration)} long"
            )
        rest = info.duration - (start or 0.0)
        length = rest if duration is None else min(duration, rest)
    if length is not None and length > core_settings.max_media_seconds:
        raise _too_long(name, length)
    return length


def _failure(
    err: ConversionFailedError, src: Path, out: Path
) -> ConversionFailedError | MissingToolError:
    """`err` from `run_tool` as one line for people, without paths."""
    exited = _EXITED.search(str(err))
    if exited is None:  # out of memory: already clear
        return err
    text = exited[1]
    if (encoder := _NO_ENCODER.search(text)) is not None:
        return MissingToolError(
            f"this ffmpeg has no {encoder[1]} encoder; set CONVERTLY_FFMPEG_PATH to a full build"
        )
    for path in (src, out):
        text = text.replace(_url(path), path.name).replace(str(path.absolute()), path.name)
    for folder in (src.absolute().parent, out.absolute().parent):
        text = text.replace(f"{folder}{os.sep}", "")
    lines = [_LOG_PREFIX.sub("", line).strip() for line in text.splitlines()]
    telling = [line for line in lines if line and not line.startswith(_GENERIC)]
    reason = telling[-1] if telling else "it gave no reason"
    return ConversionFailedError(f"ffmpeg failed on {src.name}: {reason}")
