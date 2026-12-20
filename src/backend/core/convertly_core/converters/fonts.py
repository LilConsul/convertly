"""Font containers and collection extraction."""

import re
import sys
from typing import TYPE_CHECKING, override

from pydantic import Field, NonNegativeInt, ValidationInfo, field_validator

from convertly_core.errors import InvalidInputError, InvalidOptionsError, UnsupportedConversionError
from convertly_core.framework import Module, register
from convertly_core.framework.converter import Converter
from convertly_core.framework.models import ConverterOutput

if TYPE_CHECKING:
    from pathlib import Path

    from fontTools.ttLib import TTFont

_WEB = frozenset({"woff", "woff2"})


def _ranges(value: str) -> list[range]:
    """Parse ranges without expanding them. An empty list means literal text."""
    if value.lower() == "latin":
        return [range(256)]
    if not value.upper().startswith("U+"):
        return []
    ranges = []
    for item in value.split(","):
        match = re.fullmatch(
            r"U\+([0-9A-F]{1,6})(?:-([0-9A-F]{1,6}))?", item.strip(), re.IGNORECASE
        )
        if not match:
            raise ValueError("Use Unicode ranges such as U+0041-005A,U+00E9")
        start = int(match[1], 16)
        end = int(match[2], 16) if match[2] else start
        if not start <= end <= sys.maxunicode:
            raise ValueError("Unicode ranges must be ascending and end at or below U+10FFFF")
        ranges.append(range(start, end + 1))
    return ranges


@register
class FontConverter(Converter):
    """Convert between desktop and web fonts without changing glyph outlines.

    WOFF, WOFF2 and TTC can contain either kind of font. Choose TTF for TrueType
    outlines or OTF for CFF outlines. Direct TTF to OTF and OTF to TTF conversions
    are unsupported.
    """

    name = "fonts"
    targets = _WEB | {"ttf", "otf"}
    sources = targets | {"ttc"}
    skip_pairs = frozenset({("ttf", "otf"), ("otf", "ttf")})
    requires = (Module("fontTools", extra="fonts"), Module("brotli", extra="fonts"))

    subset: str | None = Field(default=None, min_length=1)
    """Keep literal characters, comma-separated ranges like U+0041-005A,U+00E9 or latin (U+0000-00FF)."""
    drop_hinting: bool = False
    """Remove glyph hints used for rendering at small sizes."""
    index: NonNegativeInt = 0
    """Zero-based font index in a TTC collection. Defaults to the first font."""

    @field_validator("subset")
    @classmethod
    def _valid_subset(cls, value: str | None) -> str | None:
        if value is not None:
            _ranges(value)
        return value

    @field_validator("index")
    @classmethod
    def _collection_only(cls, value: int, info: ValidationInfo) -> int:
        if value and (info.context or {}).get("source") not in (None, "ttc"):
            raise ValueError("index only applies to TTC collections")
        return value

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        from fontTools.ttLib import TTFont, TTLibError, TTLibFileIsCollectionError

        out = work_dir / f"{src.stem}.{target}"
        try:
            with TTFont(src, fontNumber=self.index) as font:
                font.flavor = target if target in _WEB else None
                desktop = "otf" if font.sfntVersion == "OTTO" else "ttf"
                if font.flavor is None and target != desktop:
                    raise UnsupportedConversionError(
                        f"Cannot change font outlines. Choose {desktop.upper()} for this font.",
                        source=source,
                        target=target,
                        possible=tuple(sorted(_WEB | {desktop})),
                    )
                if self.subset is not None:
                    self._subset(font, self.subset)
                elif self.drop_hinting:
                    _drop_hinting(font)
                self.report_progress(0.5, "write")
                font.save(out)
        except TTLibFileIsCollectionError:
            message = f"This collection has no font at index {self.index}."
            raise InvalidOptionsError(
                message, errors=[{"loc": ("index",), "msg": message, "type": "value_error"}]
            ) from None
        except TTLibError:
            raise InvalidInputError(f"Cannot read this {source} font.") from None
        return ConverterOutput(files=[out])

    def _subset(self, font: TTFont, subset: str) -> None:
        from fontTools.subset import Options, Subsetter

        options = Options(hinting=not self.drop_hinting, glyph_names=True, notdef_outline=True)
        subsetter = Subsetter(options)
        if ranges := _ranges(subset):
            cmap = font.getBestCmap() or {}
            subsetter.populate(unicodes=[c for c in cmap if any(c in r for r in ranges)])
        else:
            subsetter.populate(text=subset)
        subsetter.subset(font)


def _drop_hinting(font: TTFont) -> None:
    """Avoid subsetting the entire font, which also prunes names and layout tables."""
    from fontTools.subset import Options

    if "glyf" in font:
        font["glyf"].removeHinting()
    for tag in ("CFF ", "CFF2"):
        if tag in font:
            font[tag].cff.remove_hints()
    for name in Options().hinting_tables:
        tag = name.ljust(4)  # The subsetter lists "cvt" without its trailing space.
        if tag in font:
            del font[tag]
