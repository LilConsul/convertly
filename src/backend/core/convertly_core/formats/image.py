"""Raster image formats."""

from typing import TYPE_CHECKING, override

from convertly_core.formats.base import ImageFormat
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
