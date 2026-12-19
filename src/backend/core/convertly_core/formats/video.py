"""Video formats."""

from typing import TYPE_CHECKING, override

from convertly_core.formats.base import VideoFormat

_FTYP_HEADER_SIZE = 12  # box size (4) + "ftyp" (4) + major brand (4)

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
    b"M4A ", b"M4B ", b"M4P ", b"crx ",
}  # fmt: skip
_MOV_BRANDS = {b"qt  "}
_M4V_BRANDS = {b"M4V ", b"M4VH", b"M4VP"}
_3GP_BRANDS = {b"3gp4", b"3gp5", b"3gp6", b"3g2a"}
_OLD_MOV_BOXES = {b"moov", b"mdat", b"wide"}  # files from before `ftyp` start with one of these

_PRINTABLE = 0x20

_TS_SYNC = 0x47
_TS_PACKETS = 4  # one sync byte is the letter G; four at packet distance are not text
_TS_LAYOUTS = ((188, 0), (192, 4))  # packet size, offset: .ts, and .mts with a timestamp in front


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


class Mp4(VideoFormat):
    extensions = (".mp4",)
    mime = "video/mp4"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        brands = ftyp_brands(head)
        others = _NOT_MP4_BRANDS | _MOV_BRANDS | _M4V_BRANDS | _3GP_BRANDS
        if not brands or brands[0] in others:
            return False
        return any(b in _MP4_BRANDS for b in brands)


class Webm(VideoFormat):
    label = "WebM"
    extensions = (".webm",)
    mime = "video/webm"
    priority = 20  # before Mkv: both are EBML, WebM declares its doctype

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(_EBML) and b"webm" in head


class Mkv(VideoFormat):
    extensions = (".mkv",)
    mime = "video/x-matroska"
    magic = (_EBML,)


class Mov(VideoFormat):
    extensions = (".mov", ".qt")
    mime = "video/quicktime"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        if head[4:8] in _OLD_MOV_BOXES:
            return head[0] < _PRINTABLE  # the first byte of the box size; in text it is a letter
        return not _MOV_BRANDS.isdisjoint(ftyp_brands(head)[:1])


class M4v(VideoFormat):
    extensions = (".m4v",)
    mime = "video/x-m4v"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return not _M4V_BRANDS.isdisjoint(ftyp_brands(head)[:1])


class ThreeGp(VideoFormat):
    name = "3gp"
    extensions = (".3gp", ".3g2")
    mime = "video/3gpp"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return not _3GP_BRANDS.isdisjoint(ftyp_brands(head)[:1])


class Avi(VideoFormat):
    extensions = (".avi",)
    mime = "video/x-msvideo"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(b"RIFF") and head[8:12] == b"AVI "


class Flv(VideoFormat):
    extensions = (".flv",)
    mime = "video/x-flv"
    magic = (b"FLV\x01",)


class Wmv(VideoFormat):
    extensions = (".wmv",)
    mime = "video/x-ms-wmv"
    magic = (bytes.fromhex("3026B2758E66CF11A6D900AA0062CE6C"),)  # ASF, which wma shares


class Mpeg(VideoFormat):
    extensions = (".mpeg", ".mpg")
    mime = "video/mpeg"
    aliases = ("mpg",)
    magic = (b"\x00\x00\x01\xba",)


class Ts(VideoFormat):
    label = "MPEG-TS"
    extensions = (".ts", ".mts", ".m2ts")
    mime = "video/mp2t"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return any(
            len(head) > offset + size * (_TS_PACKETS - 1)
            and all(head[offset + size * i] == _TS_SYNC for i in range(_TS_PACKETS))
            for size, offset in _TS_LAYOUTS
        )


class Ogv(VideoFormat):
    extensions = (".ogv",)
    mime = "video/ogg"
    priority = 20  # before Ogg: both start with OggS, the first packet names the codec

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(b"OggS") and b"\x80theora" in head
