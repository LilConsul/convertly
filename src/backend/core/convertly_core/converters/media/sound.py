"""ffmpeg's audio arguments, for soundtracks and for the sound of a video."""

from typing import Final

AUDIO_MAP: Final = ("-map", "0:a:0?")  # the first audio stream, if there is one

# libopus refuses the channel order "5.1(side)" that AC-3 has; these are the ones it takes. It also
# refuses more than 256 kbit/s per channel, so a higher rate needs two.
_OPUS_LAYOUTS: Final = "7.1|6.1|5.1|5.0|quad|stereo"
_OPUS_MONO_KBITS: Final = 256

# libvorbis refuses many pairs of a bitrate with a sample rate and channels (an old phone's 8 kHz,
# 7.1), and only says so once it runs. Stereo at 48 kHz works with everything in this range.
_VORBIS_FORMAT: Final = "aformat=sample_rates=48000:channel_layouts=stereo"
_VORBIS_KBITS: Final = (48, 480)


def encode_audio(encoder: str, kbits: int | None) -> tuple[str, ...]:
    """The arguments for `encoder`; `kbits` is None for a lossless one."""
    if kbits is None:
        return "-c:a", encoder
    filters: tuple[str, ...] = ()
    if encoder == "libopus":
        layouts = _OPUS_LAYOUTS if kbits > _OPUS_MONO_KBITS else f"{_OPUS_LAYOUTS}|mono"
        filters = ("-af", f"aformat=channel_layouts={layouts}")
    elif encoder == "libvorbis":
        low, high = _VORBIS_KBITS
        kbits = min(max(kbits, low), high)
        filters = ("-af", _VORBIS_FORMAT)
    return "-c:a", encoder, "-b:a", f"{kbits}k", *filters
