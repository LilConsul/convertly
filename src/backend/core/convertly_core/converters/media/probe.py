"""What a media file holds, read from the text `ffmpeg -i` prints (a download has no ffprobe)."""

import re
from dataclasses import dataclass

# Indented by exactly two spaces; the values of tags, which the file chooses, sit deeper.
_DURATION = re.compile(r"^ {2}Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?),", re.MULTILINE)
_STREAM = re.compile(
    r"^ {2}Stream #0:(\d+)(?:\[\w+\])?(?:\([^)]*\))?: (Video|Audio): (.*)$", re.MULTILINE
)
_COVER = "(attached pic)"
_COVER_CODECS = ("mjpeg", "png")  # what every format with cover art takes
_SAMPLE_RATE = re.compile(r", (\d+) Hz")


@dataclass(frozen=True, slots=True)
class MediaInfo:
    """The length of a media file and what it holds.

    Attributes:
        duration: Length in seconds, or None when the file does not say.
        has_video: Whether it has a video stream; a cover picture is none.
        has_audio: Whether it has an audio stream.
        sample_rate: Samples per second of the first audio stream, if it says.
        cover: Index of the stream with the cover picture, when it is a JPEG or PNG.
    """

    duration: float | None
    has_video: bool
    has_audio: bool
    sample_rate: int | None = None
    cover: int | None = None


def parse_probe(stderr: str) -> MediaInfo:
    """Read the output of ``ffmpeg -i FILE``; a file it could not read has no streams."""
    length = _DURATION.search(stderr)
    streams = [(int(m[1]), m[2], m[3]) for m in _STREAM.finditer(stderr)]
    sound = next((text for _, kind, text in streams if kind == "Audio"), "")
    rate = _SAMPLE_RATE.search(sound)
    return MediaInfo(
        duration=None
        if length is None
        else int(length[1]) * 3600 + int(length[2]) * 60 + float(length[3]),
        has_video=any(kind == "Video" and _COVER not in text for _, kind, text in streams),
        has_audio=any(kind == "Audio" for _, kind, _ in streams),
        sample_rate=None if rate is None else int(rate[1]),
        cover=next(
            (i for i, _, text in streams if _COVER in text and text.startswith(_COVER_CODECS)), None
        ),
    )
