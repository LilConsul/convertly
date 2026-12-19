"""Audio formats."""

from typing import TYPE_CHECKING, override

from convertly_core.formats.base import AudioFormat

if TYPE_CHECKING:
    from pathlib import Path

_MP3_SYNC_BYTE = 0xFF  # an MPEG audio frame starts with 11 set bits: 0xFF then 0b111xxxxx
_MP3_SYNC_MASK = 0xE0


class Mp3(AudioFormat):
    extensions = (".mp3",)
    mime = "audio/mpeg"
    priority = 1  # the frame-sync check is loose; run it after strict signatures

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        if head.startswith(b"ID3"):
            return True
        return (
            len(head) > 1
            and head[0] == _MP3_SYNC_BYTE
            and head[1] & _MP3_SYNC_MASK == _MP3_SYNC_MASK
        )


class Wav(AudioFormat):
    extensions = (".wav",)
    mime = "audio/wav"
    compressed = False

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(b"RIFF") and head[8:12] == b"WAVE"


class Ogg(AudioFormat):
    label = "Ogg"
    extensions = (".ogg",)
    mime = "audio/ogg"
    magic = (b"OggS",)


class Flac(AudioFormat):
    extensions = (".flac",)
    mime = "audio/flac"
    magic = (b"fLaC",)


class Opus(AudioFormat):
    label = "Opus"
    extensions = (".opus",)
    mime = "audio/opus"
    priority = 20  # before Ogg: both start with OggS, the first packet names the codec

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(b"OggS") and b"OpusHead" in head


class M4a(AudioFormat):
    extensions = (".m4a",)
    mime = "audio/mp4"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head[4:12] == b"ftypM4A "
