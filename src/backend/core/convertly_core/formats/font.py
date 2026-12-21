"""Desktop fonts, font collections and compressed web fonts."""

from typing import TYPE_CHECKING, override

from convertly_core.formats.base import Format

if TYPE_CHECKING:
    from pathlib import Path


class FontFormat(Format, family="font"):
    """Base for font formats."""


class Ttf(FontFormat):
    extensions = (".ttf",)
    mime = "font/ttf"
    compressed = False
    magic = (b"\x00\x01\x00\x00", b"true")

    @classmethod
    @override
    def sniff(cls, head: bytes, path: Path) -> bool:
        # Legacy TrueType has a binary table directory. Plain "true" is valid JSON.
        return super().sniff(head, path) and b"\x00" in head


class Otf(FontFormat):
    extensions = (".otf",)
    mime = "font/otf"
    compressed = False
    magic = (b"OTTO",)


class Ttc(FontFormat):
    extensions = (".ttc",)
    mime = "font/collection"
    compressed = False
    magic = (b"ttcf",)


class Woff(FontFormat):
    extensions = (".woff",)
    mime = "font/woff"
    magic = (b"wOFF",)


class Woff2(FontFormat):
    extensions = (".woff2",)
    mime = "font/woff2"
    magic = (b"wOF2",)
