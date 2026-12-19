"""ffmpeg's audio arguments, for audio files, for soundtracks and for the sound of a video."""

from typing import TYPE_CHECKING, Final, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Sequence

AUDIO_MAP: Final = ("-map", "0:a:0?")  # the first audio stream, if there is one


class AudioOutput(NamedTuple):
    """How an audio format is written; `kbits` is the default bitrate, None for a lossless one."""

    encoder: str
    kbits: int | None
    muxer: str
    cover: bool = False  # whether the file can hold a cover picture
    tags: tuple[str, ...] = ()  # what the muxer needs to write tags


_ID3: Final = ("-write_id3v2", "1")

AUDIO_OUTPUTS: Final[dict[str, AudioOutput]] = {
    "mp3": AudioOutput("libmp3lame", 192, "mp3", cover=True),
    "m4a": AudioOutput("aac", 192, "ipod", cover=True),
    "aac": AudioOutput("aac", 192, "adts", tags=_ID3),
    "ogg": AudioOutput("libvorbis", 160, "ogg"),
    "opus": AudioOutput("libopus", 128, "opus"),
    "wav": AudioOutput("pcm_s16le", None, "wav"),
    "flac": AudioOutput("flac", None, "flac", cover=True),
    "alac": AudioOutput("alac", None, "ipod", cover=True),
    "aiff": AudioOutput("pcm_s16be", None, "aiff", cover=True, tags=_ID3),
}
LOSSY: Final = frozenset(
    target for target, output in AUDIO_OUTPUTS.items() if output.kbits is not None
)

# libopus refuses the channel order "5.1(side)" that AC-3 has; these are the ones it takes. It also
# refuses more than 256 kbit/s per channel, so a higher rate needs two.
_OPUS_LAYOUTS: Final = "7.1|6.1|5.1|5.0|quad|stereo"
_OPUS_MONO_KBITS: Final = 256

# libvorbis refuses many pairs of a bitrate with a sample rate and channels (an old phone's 8 kHz,
# 7.1), and only says so once it runs. So both are always set, stereo at 48 kHz unless asked
# otherwise, and the bitrate is moved into what it takes: (lowest, highest) for mono and stereo.
_VORBIS_RATE: Final = 48000
_VORBIS_KBITS: Final[dict[int, tuple[tuple[int, int], tuple[int, int]]]] = {
    8000: ((32, 40), (32, 80)),
    11025: ((32, 48), (32, 96)),
    12000: ((32, 48), (32, 96)),
    16000: ((32, 96), (32, 192)),
    22050: ((32, 80), (32, 160)),
    24000: ((32, 80), (32, 160)),
    32000: ((32, 190), (40, 380)),
    44100: ((32, 240), (48, 480)),
    48000: ((32, 240), (48, 480)),
}

_LAYOUTS: Final = {1: "mono", 2: "stereo"}

_MPEG_RATES: Final = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)
SAMPLE_RATES: Final[dict[str, tuple[int, ...]]] = {
    "libmp3lame": _MPEG_RATES,
    "libvorbis": tuple(_VORBIS_KBITS),
    "libopus": (8000, 12000, 16000, 24000, 48000),
    "aac": (*_MPEG_RATES, 64000, 88200, 96000),
}
"""The sample rates each lossy encoder takes; the lossless ones take any."""


def encode_audio(
    encoder: str,
    kbits: int | None,
    *,
    sample_rate: int | None = None,
    channels: int | None = None,
    filters: Sequence[str] = (),
) -> tuple[str, ...]:
    """The arguments for `encoder`.

    Args:
        encoder: ffmpeg's name of it.
        kbits: The bitrate in kbit/s; None for a lossless encoder.
        sample_rate: Samples per second, one that `encoder` takes; None keeps the input's.
        channels: 1 or 2; None keeps the input's.
        filters: Filters to run on the sound first, once it has its channels.
    """
    layouts = None if channels is None else _LAYOUTS[channels]
    if encoder == "libvorbis":
        sample_rate = sample_rate or _VORBIS_RATE
        channels = channels or 2
        layouts = _LAYOUTS[channels]
        if kbits is not None:
            low, high = _VORBIS_KBITS[sample_rate][channels - 1]
            kbits = min(max(kbits, low), high)
    elif encoder == "libopus" and kbits is not None:
        if channels == 1:
            kbits = min(kbits, _OPUS_MONO_KBITS)
        elif channels is None:
            layouts = _OPUS_LAYOUTS if kbits > _OPUS_MONO_KBITS else f"{_OPUS_LAYOUTS}|mono"
    chain = [
        *(() if layouts is None else (f"aformat=channel_layouts={layouts}",)),
        *filters,
        *(() if sample_rate is None else (f"aresample={sample_rate}",)),
    ]
    return (
        *("-c:a", encoder),
        *(() if kbits is None else ("-b:a", f"{kbits}k")),
        *(("-af", ",".join(chain)) if chain else ()),
    )
