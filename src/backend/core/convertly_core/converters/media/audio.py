"""Audio to audio, with ffmpeg."""

from typing import TYPE_CHECKING, Annotated, Final, override

from pydantic import Field, ValidationInfo, field_validator

from convertly_core.converters.media.base import COVER_SHARE, MediaConverter
from convertly_core.converters.media.sound import (
    AUDIO_MAP,
    AUDIO_OUTPUTS,
    LOSSY,
    SAMPLE_RATES,
    encode_audio,
)
from convertly_core.errors import InvalidInputError
from convertly_core.formats import FORMATS, detect_format
from convertly_core.framework import register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import Bitrate, Timestamp, only_for

if TYPE_CHECKING:
    from pathlib import Path

    from convertly_core.converters.media.probe import MediaInfo


# EBU R128: -23 LUFS, with peaks below -1 dBTP. The filter puts out 192 kHz whatever it gets.
_LOUDNORM: Final = "loudnorm=I=-23:TP=-1:LRA=11"
_FALLBACK_RATE: Final = 48000


@register
class AudioConverter(MediaConverter):
    """Convert audio to another format, with ffmpeg. The first audio stream is used."""

    name = "audio"
    # Whatever it writes it also reads, and these it only reads.
    sources = frozenset({*AUDIO_OUTPUTS, "wma", "amr", "ape", "mka", "ac3"})
    targets = frozenset(AUDIO_OUTPUTS)

    bitrate: Bitrate | None = Field(None, json_schema_extra=only_for(*LOSSY))
    """Audio bitrate in kbit/s, such as 192k. The default depends on the format."""

    sample_rate: Annotated[int, Field(ge=8000, le=192_000)] | None = None
    """Samples per second, such as 44100. By default as in the input, if the format has that rate."""

    channels: Annotated[int, Field(ge=1, le=2)] | None = None
    """1 for mono, 2 for stereo. By default as in the input; ogg is always stereo then."""

    normalize: bool = False
    """Bring the loudness to the broadcast level (EBU R128, -23 LUFS)."""

    start: Timestamp | None = None
    """Where to begin: seconds, or a time such as 1:30."""

    duration: Annotated[Timestamp, Field(gt=0)] | None = None
    """How much to convert: seconds, or a time such as 1:30. By default up to the end."""

    strip_metadata: bool = False
    """Remove the tags (title, artist, album) and the cover picture."""

    @field_validator("sample_rate")
    @classmethod
    def _rate_the_encoder_has(cls, value: int | None, info: ValidationInfo) -> int | None:
        output = AUDIO_OUTPUTS.get((info.context or {}).get("target", ""))
        rates = None if output is None else SAMPLE_RATES.get(output.encoder)
        if value is None or rates is None or value in rates:
            return value
        target = (info.context or {})["target"]
        listed = ", ".join(str(rate) for rate in rates)
        raise ValueError(f"{target} has no sample rate {value}; it has {listed}")

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        info = self._probe(src)
        if not info.has_audio:
            raise InvalidInputError(f"{src.name} has no sound")
        out = work_dir / f"{src.stem}.{FORMATS[target].saved_as}"
        output = AUDIO_OUTPUTS[target]
        muxer = (*(() if self.strip_metadata else output.tags), "-f", output.muxer)
        rate = self.sample_rate
        if self.normalize and rate is None:
            rate = self._own_rate(info, output.encoder)
        args = (
            *AUDIO_MAP,
            *encode_audio(
                output.encoder,
                None if output.kbits is None else self.bitrate or output.kbits,
                sample_rate=rate,
                channels=self.channels,
                filters=(_LOUDNORM,) if self.normalize else (),
            ),
            *self._tag_args(src),
            *muxer,
        )
        cover = info.cover if output.cover and not self.strip_metadata else None
        sound = out if cover is None else out.with_name(f"{out.stem}-sound{out.suffix}")
        self._encode(
            src,
            sound,
            args,
            info=info,
            start=self.start,
            duration=self.duration,
            span=(0.0, 1.0 if cover is None else COVER_SHARE),
            picture=False,
        )
        if cover is not None:
            self._attach_cover(sound, src, out, cover=cover, args=muxer)
        return ConverterOutput(files=[out])

    @staticmethod
    def _own_rate(info: MediaInfo, encoder: str) -> int:
        """The input's sample rate, or the nearest one that `encoder` takes."""
        rate = info.sample_rate or _FALLBACK_RATE
        return min(SAMPLE_RATES.get(encoder, (rate,)), key=lambda known: abs(known - rate))

    def _tag_args(self, src: Path) -> tuple[str, ...]:
        """What keeps the tags of an Ogg file, which has them on the stream, not on the file."""
        if self.strip_metadata or detect_format(src, check_text=False) not in ("ogg", "opus"):
            return ()
        return "-map_metadata", "0:s:a:0"
