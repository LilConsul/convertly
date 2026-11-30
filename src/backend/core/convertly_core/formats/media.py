"""Video and audio formats."""

from pathlib import Path
from typing import override

from convertly_core.formats.base import Format

_EBML = b"\x1a\x45\xdf\xa3"


# --- video -------------------------------------------------------------------------------
class Mp4(Format):
    extensions = (".mp4",)
    mime = "video/mp4"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head[4:8] == b"ftyp"


class Webm(Format):
    extensions = (".webm",)
    mime = "video/webm"
    priority = 20  # before Mkv: both are EBML, WebM declares its doctype

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(_EBML) and b"webm" in head


class Mkv(Format):
    extensions = (".mkv",)
    mime = "video/x-matroska"
    magic = (_EBML,)


# --- audio -------------------------------------------------------------------------------
class Mp3(Format):
    extensions = (".mp3",)
    mime = "audio/mpeg"
    priority = 1  # the frame-sync check is loose; run it after strict signatures

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        if head.startswith(b"ID3"):
            return True
        return len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0


class Wav(Format):
    extensions = (".wav",)
    mime = "audio/wav"
    compressed = False

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(b"RIFF") and head[8:12] == b"WAVE"


class Ogg(Format):
    extensions = (".ogg",)
    mime = "audio/ogg"
    magic = (b"OggS",)


class Flac(Format):
    extensions = (".flac",)
    mime = "audio/flac"
    magic = (b"fLaC",)
