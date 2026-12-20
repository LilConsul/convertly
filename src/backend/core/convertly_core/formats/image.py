"""Raster and vector image formats."""

import re
from os import SEEK_END
from typing import TYPE_CHECKING, override

from convertly_core.formats.base import ImageFormat, TextFormat
from convertly_core.formats.bmff import ftyp_brands, image_format

if TYPE_CHECKING:
    from pathlib import Path


class Png(ImageFormat):
    extensions = (".png",)
    mime = "image/png"
    magic = (b"\x89PNG\r\n\x1a\n",)


class Jpg(ImageFormat):
    label = "JPEG"
    extensions = (".jpg", ".jpeg", ".jpe")
    mime = "image/jpeg"
    aliases = ("jpeg", "jpe")
    magic = (b"\xff\xd8\xff",)


class Jp2(ImageFormat):
    label = "JPEG 2000"
    extensions = (".jp2",)
    mime = "image/jp2"
    magic = (b"\x00\x00\x00\x0cjP  \r\n\x87\n",)


class J2k(ImageFormat):
    label = "JPEG 2000 codestream"
    extensions = (".j2k", ".j2c", ".jpc")
    aliases = ("j2c", "jpc")
    mime = "image/j2c"
    magic = (b"\xff\x4f\xff\x51",)


class Gif(ImageFormat):
    extensions = (".gif",)
    mime = "image/gif"
    magic = (b"GIF87a", b"GIF89a")


class Bmp(ImageFormat):
    extensions = (".bmp",)
    mime = "image/bmp"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        # "BM" alone also starts plain text; the reserved header bytes must be zero.
        return head.startswith(b"BM") and head[6:10] == b"\x00\x00\x00\x00"


class Tiff(ImageFormat):
    extensions = (".tiff", ".tif")
    mime = "image/tiff"
    aliases = ("tif",)
    magic = (b"II*\x00", b"MM\x00*")


class Webp(ImageFormat):
    label = "WebP"
    extensions = (".webp",)
    mime = "image/webp"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(b"RIFF") and head[8:12] == b"WEBP"


class Avif(ImageFormat):
    extensions = (".avif", ".avifs")
    aliases = ("avifs",)
    mime = "image/avif"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return image_format(ftyp_brands(head)) == cls.name


class Heic(ImageFormat):
    label = "HEIC / HEIF"
    extensions = (".heic", ".heif", ".heics", ".heifs")
    aliases = ("heif", "heics", "heifs")
    mime = "image/heic"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return image_format(ftyp_brands(head)) == cls.name


class Ico(ImageFormat):
    extensions = (".ico",)
    mime = "image/vnd.microsoft.icon"
    magic = (b"\x00\x00\x01\x00",)
    priority = 5  # this prefix can also be the size of an ISO media box


_TGA_FOOTER = b"TRUEVISION-XFILE.\x00"
_TGA_HEADER_SIZE = 18
_TGA_DEPTHS = {1: {8}, 2: {16, 24, 32}, 3: {1, 8, 16}}


class Tga(ImageFormat):
    extensions = (".tga",)
    mime = "image/x-tga"
    priority = 1  # TGA has no fixed prefix

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        if len(head) <= _TGA_HEADER_SIZE:
            return False
        image_type = head[2] & ~8  # bit 3 selects run-length encoding
        if (
            head[1] not in (0, 1)
            or head[16] not in _TGA_DEPTHS.get(image_type, ())
            or b"\x00\x00" in (head[12:14], head[14:16])
        ):
            return False
        if path.suffix.lower() in cls.extensions:
            return True  # original TGA files did not have a footer
        with path.open("rb") as file:
            file.seek(-len(_TGA_FOOTER), SEEK_END)
            return file.read(len(_TGA_FOOTER)) == _TGA_FOOTER


_NETPBM_SEPARATOR = rb"(?:\s|#[^\r\n]*[\r\n])+"
_NETPBM_DIMENSIONS = re.compile(
    _NETPBM_SEPARATOR + rb"[0-9]+" + _NETPBM_SEPARATOR + rb"[0-9]+(?=[\s#])"
)


class _Netpbm(ImageFormat, abstract=True):
    """Portable bitmap, graymap or pixmap, with plain and binary signatures."""

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(cls.magic) and _NETPBM_DIMENSIONS.match(head, 2) is not None


class Pbm(_Netpbm):
    extensions = (".pbm",)
    mime = "image/x-portable-bitmap"
    magic = (b"P1", b"P4")


class Pgm(_Netpbm):
    extensions = (".pgm",)
    mime = "image/x-portable-graymap"
    magic = (b"P2", b"P5")


class Ppm(_Netpbm):
    extensions = (".ppm",)
    mime = "image/x-portable-pixmap"
    magic = (b"P3", b"P6")


class Pcx(ImageFormat):
    extensions = (".pcx",)
    mime = "image/vnd.zbrush.pcx"
    magic = (b"\x0a\x00\x01", b"\x0a\x02\x01", b"\x0a\x03\x01", b"\x0a\x05\x01")


class Qoi(ImageFormat):
    extensions = (".qoi",)
    mime = "image/qoi"
    magic = (b"qoif",)


class Psd(ImageFormat):
    extensions = (".psd",)
    mime = "image/vnd.adobe.photoshop"
    magic = (b"8BPS\x00\x01",)


class Dds(ImageFormat):
    extensions = (".dds",)
    mime = "image/vnd.ms-dds"
    magic = (b"DDS |\x00\x00\x00",)  # signature followed by the 124-byte header size


class Svg(TextFormat):
    category = ImageFormat.category
    extensions = (".svg",)
    mime = "image/svg+xml"

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        from convertly_core.formats.parsing import check_xml

        if check_xml(text) != "svg":
            raise ValueError("Expected an <svg> root element")


class Svgz(ImageFormat):
    extensions = (".svgz",)
    mime = Svg.mime
    magic = (b"\x1f\x8b",)

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return path.suffix.lower() in cls.extensions and super().sniff(head, path)
