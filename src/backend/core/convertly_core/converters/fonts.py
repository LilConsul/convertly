"""Font containers and collection extraction."""

from typing import TYPE_CHECKING, override

from pydantic import NonNegativeInt, ValidationInfo, field_validator

from convertly_core.errors import InvalidInputError, InvalidOptionsError, UnsupportedConversionError
from convertly_core.framework import Module, register
from convertly_core.framework.converter import Converter
from convertly_core.framework.models import ConverterOutput

if TYPE_CHECKING:
    from pathlib import Path

_WEB = frozenset({"woff", "woff2"})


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

    index: NonNegativeInt = 0
    """Zero-based font index in a TTC collection. Defaults to the first font."""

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
                desktop = "otf" if font.sfntVersion == "OTTO" else "ttf"
                if target not in _WEB and target != desktop:
                    raise UnsupportedConversionError(
                        f"Cannot change font outlines. Choose {desktop.upper()} for this font.",
                        source=source,
                        target=target,
                        possible=tuple(sorted(_WEB | {desktop})),
                    )
                self.report_progress(0.5, "write")
                font.flavor = target if target in _WEB else None
                font.save(out)
        except TTLibFileIsCollectionError:
            message = f"This collection has no font at index {self.index}."
            raise InvalidOptionsError(
                message, errors=[{"loc": ("index",), "msg": message, "type": "value_error"}]
            ) from None
        except TTLibError:
            raise InvalidInputError(f"Cannot read this {source} font.") from None
        return ConverterOutput(files=[out])
