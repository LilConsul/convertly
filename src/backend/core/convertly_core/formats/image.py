"""Raster image formats."""

from typing import TYPE_CHECKING, override

from convertly_core.formats.base import Category, Format

if TYPE_CHECKING:
    from pathlib import Path


class Png(Format):
    category = Category.IMAGE
    extensions = (".png",)
    mime = "image/png"
    magic = (b"\x89PNG\r\n\x1a\n",)


class Jpg(Format):
    category = Category.IMAGE
    extensions = (".jpg", ".jpeg", ".jpe")
    mime = "image/jpeg"
    aliases = ("jpeg", "jpe")
    magic = (b"\xff\xd8\xff",)


class Gif(Format):
    category = Category.IMAGE
    extensions = (".gif",)
    mime = "image/gif"
    magic = (b"GIF87a", b"GIF89a")


class Bmp(Format):
    category = Category.IMAGE
    extensions = (".bmp",)
    mime = "image/bmp"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        # "BM" alone also starts plain text; the reserved header bytes must be zero.
        return head.startswith(b"BM") and head[6:10] == b"\x00\x00\x00\x00"


class Tiff(Format):
    category = Category.IMAGE
    extensions = (".tiff", ".tif")
    mime = "image/tiff"
    aliases = ("tif",)
    magic = (b"II*\x00", b"MM\x00*")


class Webp(Format):
    category = Category.IMAGE
    extensions = (".webp",)
    mime = "image/webp"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(b"RIFF") and head[8:12] == b"WEBP"
