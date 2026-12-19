"""What a media file holds, read from the text `ffmpeg -i` prints (a download has no ffprobe)."""

import re
from dataclasses import dataclass

# Indented by exactly two spaces; the values of tags, which the file chooses, sit deeper.
_DURATION = re.compile(r"^ {2}Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?),", re.MULTILINE)
_STREAM = re.compile(
    r"^ {2}Stream #0:\d+(?:\[\w+\])?(?:\([^)]*\))?: (Video|Audio): (.*)$", re.MULTILINE
)
_COVER = "(attached pic)"


@dataclass(frozen=True, slots=True)
class MediaInfo:
    """The length of a media file and what it holds.

    Attributes:
        duration: Length in seconds, or None when the file does not say.
        has_video: Whether it has a video stream; a cover picture is none.
        has_audio: Whether it has an audio stream.
    """

    duration: float | None
    has_video: bool
    has_audio: bool


def parse_probe(stderr: str) -> MediaInfo:
    """Read the output of ``ffmpeg -i FILE``; a file it could not read has no streams."""
    length = _DURATION.search(stderr)
    streams = [(m[1], m[2]) for m in _STREAM.finditer(stderr)]
    return MediaInfo(
        duration=None
        if length is None
        else int(length[1]) * 3600 + int(length[2]) * 60 + float(length[3]),
        has_video=any(kind == "Video" and _COVER not in text for kind, text in streams),
        has_audio=any(kind == "Audio" for kind, _ in streams),
    )
