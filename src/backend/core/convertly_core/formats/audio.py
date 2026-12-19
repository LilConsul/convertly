"""Audio formats."""

from typing import TYPE_CHECKING, override

from convertly_core.formats.base import AudioFormat
from convertly_core.formats.containers import (
    after_id3,
    asf_is_audio,
    matroska_is_audio,
    mp4_codec,
)

if TYPE_CHECKING:
    from pathlib import Path

_MP3_SYNC_BYTE = 0xFF  # an MPEG audio frame starts with 11 set bits: 0xFF then 0b111xxxxx
_MP3_SYNC_MASK = 0xE0
# The two layer bits tell them apart: 00 is reserved in MPEG audio, and what AAC (ADTS) has.
_LAYER_MASK = 0x06
_ADTS_SYNC_MASK = 0xF6  # 12 set sync bits, any MPEG version, layer 00, with or without a checksum
_ADTS_SYNC = 0xF0

_M4A_HEAD = b"ftypM4A "
_EBML = b"\x1a\x45\xdf\xa3"
_ASF = bytes.fromhex("3026B2758E66CF11A6D900AA0062CE6C")
_APE_VERSIONS = range(3800, 4200)  # times 1000; older files cannot be decoded


def _is_adts(frame: bytes) -> bool:
    return (
        len(frame) > 1 and frame[0] == _MP3_SYNC_BYTE and frame[1] & _ADTS_SYNC_MASK == _ADTS_SYNC
    )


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
            and head[1] & _LAYER_MASK != 0
        )


class Aac(AudioFormat):
    extensions = (".aac",)
    mime = "audio/aac"
    priority = 2  # before Mp3: both may start with an ID3 tag, the first frame tells them apart

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return _is_adts(after_id3(head, path))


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
        return head[4:12] == _M4A_HEAD


class Alac(AudioFormat):
    extensions = (".alac",)
    saved_as = "m4a"  # what players open
    mime = "audio/mp4"
    priority = 20  # before M4a: the same container, the codec inside differs

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head[4:12] == _M4A_HEAD and mp4_codec(path) == b"alac"


class Aiff(AudioFormat):
    extensions = (".aiff", ".aif", ".aifc")
    mime = "audio/aiff"
    aliases = ("aif",)
    compressed = False

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(b"FORM") and head[8:12] in (b"AIFF", b"AIFC")


class Wma(AudioFormat):
    extensions = (".wma",)
    mime = "audio/x-ms-wma"
    priority = 20  # before Wmv: both are ASF, the streams inside differ

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(_ASF) and asf_is_audio(path)


class Amr(AudioFormat):
    extensions = (".amr", ".awb")
    mime = "audio/amr"
    magic = (b"#!AMR\n", b"#!AMR-WB\n")


class Ape(AudioFormat):
    extensions = (".ape",)
    mime = "audio/x-ape"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(b"MAC ") and int.from_bytes(head[4:6], "little") in _APE_VERSIONS


class Mka(AudioFormat):
    extensions = (".mka",)
    mime = "audio/x-matroska"
    priority = 20  # before Mkv: the same container, without video

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(_EBML) and b"webm" not in head and matroska_is_audio(path)


class Ac3(AudioFormat):
    extensions = (".ac3",)
    mime = "audio/ac3"
    magic = (b"\x0b\x77",)
