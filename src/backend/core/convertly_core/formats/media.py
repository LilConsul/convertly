"""Video and audio formats."""

from typing import TYPE_CHECKING, override

from convertly_core.formats.base import Category, Format

_FTYP_HEADER_SIZE = 12  # box size (4) + "ftyp" (4) + major brand (4)
_MP3_SYNC_BYTE = 0xFF  # an MPEG audio frame starts with 11 set bits: 0xFF then 0b111xxxxx
_MP3_SYNC_MASK = 0xE0

if TYPE_CHECKING:
    from pathlib import Path

_EBML = b"\x1a\x45\xdf\xa3"

# ISO base media files (MP4, MOV, M4A, AVIF, HEIC, 3GP, ...) all start with an `ftyp` box.
# What the file really is lives in its brands: the major brand, then compatible brands.
_MP4_BRANDS = {b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"dash"}
_NOT_MP4_BRANDS = {
    # still images (AVIF, HEIF/HEIC)
    b"avif", b"avis", b"mif1", b"msf1", b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx",
    # audio-only and other containers
    b"M4A ", b"M4B ", b"M4P ", b"qt  ", b"3gp4", b"3gp5", b"3gp6", b"3g2a", b"crx ",
}  # fmt: skip


def ftyp_brands(head: bytes) -> list[bytes]:
    """The brands of an ISO base media file: major brand first, then compatible brands.

    Args:
        head: The first bytes of the file.

    Returns:
        The brands, or an empty list if `head` does not start with an `ftyp` box.
    """
    if head[4:8] != b"ftyp" or len(head) < _FTYP_HEADER_SIZE:
        return []
    size = min(int.from_bytes(head[:4], "big"), len(head))
    return [head[8:12]] + [head[i : i + 4] for i in range(16, size - 3, 4)]


# --- video -------------------------------------------------------------------------------
class Mp4(Format):
    category = Category.VIDEO
    extensions = (".mp4",)
    mime = "video/mp4"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        brands = ftyp_brands(head)
        if not brands or brands[0] in _NOT_MP4_BRANDS:
            return False
        return any(b in _MP4_BRANDS for b in brands)


class Webm(Format):
    category = Category.VIDEO
    extensions = (".webm",)
    mime = "video/webm"
    priority = 20  # before Mkv: both are EBML, WebM declares its doctype

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(_EBML) and b"webm" in head


class Mkv(Format):
    category = Category.VIDEO
    extensions = (".mkv",)
    mime = "video/x-matroska"
    magic = (_EBML,)


# --- audio -------------------------------------------------------------------------------
class Mp3(Format):
    category = Category.AUDIO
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


class Wav(Format):
    category = Category.AUDIO
    extensions = (".wav",)
    mime = "audio/wav"
    compressed = False

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(b"RIFF") and head[8:12] == b"WAVE"


class Ogg(Format):
    category = Category.AUDIO
    extensions = (".ogg",)
    mime = "audio/ogg"
    magic = (b"OggS",)


class Flac(Format):
    category = Category.AUDIO
    extensions = (".flac",)
    mime = "audio/flac"
    magic = (b"fLaC",)
