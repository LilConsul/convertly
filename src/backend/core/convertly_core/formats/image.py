"""Raster image formats."""

from typing import TYPE_CHECKING, override

from convertly_core.formats.base import Format

if TYPE_CHECKING:
    from pathlib import Path


class Png(Format):
    extensions = (".png",)
    mime = "image/png"
    magic = (b"\x89PNG\r\n\x1a\n",)


class Jpg(Format):
    extensions = (".jpg", ".jpeg", ".jpe")
    mime = "image/jpeg"
    aliases = ("jpeg", "jpe")
    magic = (b"\xff\xd8\xff",)


class Gif(Format):
    extensions = (".gif",)
    mime = "image/gif"
    magic = (b"GIF87a", b"GIF89a")


class Bmp(Format):
    extensions = (".bmp",)
    mime = "image/bmp"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        # "BM" alone also starts plain text; the reserved header bytes must be zero.
        return head.startswith(b"BM") and head[6:10] == b"\x00\x00\x00\x00"


class Tiff(Format):
    extensions = (".tiff", ".tif")
    mime = "image/tiff"
    aliases = ("tif",)
    magic = (b"II*\x00", b"MM\x00*")


class Webp(Format):
    extensions = (".webp",)
    mime = "image/webp"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(b"RIFF") and head[8:12] == b"WEBP"
