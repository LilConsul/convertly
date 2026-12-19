"""The sound of a video as an audio file, with ffmpeg."""

from typing import TYPE_CHECKING, Annotated, override

from pydantic import Field

from convertly_core.converters.media.base import VIDEO_SOURCES, MediaConverter
from convertly_core.converters.media.sound import AUDIO_MAP, AUDIO_OUTPUTS, LOSSY, encode_audio
from convertly_core.errors import InvalidInputError
from convertly_core.framework import register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import Bitrate, Timestamp, only_for

if TYPE_CHECKING:
    from pathlib import Path


@register
class SoundtrackConverter(MediaConverter):
    """Save the sound of a video as an audio file, with ffmpeg. The first audio stream is used."""

    name = "soundtrack"
    sources = VIDEO_SOURCES
    targets = frozenset(AUDIO_OUTPUTS) - {"aac", "aiff", "alac"}

    start: Timestamp | None = None
    """Where to begin: seconds, or a time such as 1:30."""

    duration: Annotated[Timestamp, Field(gt=0)] | None = None
    """How much to convert: seconds, or a time such as 1:30. By default up to the end."""

    audio_bitrate: Bitrate | None = Field(None, json_schema_extra=only_for(*(LOSSY & targets)))
    """Audio bitrate in kbit/s, such as 192k. The default depends on the format."""

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        info = self._probe(src)
        if not info.has_audio:
            raise InvalidInputError(f"{src.name} has no sound")
        out = work_dir / f"{src.stem}.{target}"
        output = AUDIO_OUTPUTS[target]
        kbits = None if output.kbits is None else self.audio_bitrate or output.kbits
        args = (*AUDIO_MAP, *encode_audio(output.encoder, kbits), "-f", output.muxer)
        self._encode(
            src,
            out,
            args,
            info=info,
            start=self.start,
            duration=self.duration,
            picture=False,
        )
        return ConverterOutput(files=[out])
