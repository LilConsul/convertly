"""Plain-text formats, recognized by extension and confirmed by content."""

import json
import re
from typing import ClassVar, override

from convertly_core.formats.base import TextFormat


class Csv(TextFormat):
    extensions = (".csv",)
    mime = "text/csv"


class Json(TextFormat):
    extensions = (".json",)
    mime = "application/json"

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        json.loads(text)


class Md(TextFormat):
    label = "Markdown"
    extensions = (".md", ".markdown")
    mime = "text/markdown"
    aliases = ("markdown",)


class Html(TextFormat):
    extensions = (".html", ".htm")
    mime = "text/html"
    aliases = ("htm",)


class Txt(TextFormat):
    extensions = (".txt",)
    mime = "text/plain"


class SubtitleFormat(TextFormat, abstract=True):
    """Subtitles, confirmed by how the file starts. Old files are often cp1250, cp1251, ...

    Attributes:
        start: Matched at the beginning of the text. It covers just enough of the file to tell
            the format apart, so a long file is not parsed twice.
    """

    legacy_encodings = True
    start: ClassVar[re.Pattern[str]]

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        if not cls.start.match(text):
            raise ValueError(f"Not a {cls.label} file")


class Srt(SubtitleFormat):
    label = "SubRip"
    extensions = (".srt",)
    mime = "application/x-subrip"
    aliases = ("subrip",)
    start = re.compile(r"\s*\d+[ \t]*\r?\n[ \t]*\d{1,2}:\d{1,2}:\d{1,2}[,.]\d{1,3}[ \t]*-->")


class Vtt(SubtitleFormat):
    label = "WebVTT"
    extensions = (".vtt",)
    mime = "text/vtt"
    aliases = ("webvtt",)
    start = re.compile(r"WEBVTT(?:\s|\Z)")


def _substation(styles: str) -> re.Pattern[str]:
    """ASS and SSA share the layout and differ in the styles section, which sets their fields."""
    return re.compile(
        rf"\s*\[Script Info\].*?^[ \t]*\[{re.escape(styles)}\]",
        re.IGNORECASE | re.DOTALL | re.MULTILINE,
    )


class Ass(SubtitleFormat):
    extensions = (".ass",)
    mime = "text/x-ssa"
    start = _substation("V4+ Styles")


class Ssa(SubtitleFormat):
    extensions = (".ssa",)
    mime = "text/x-ssa"
    start = _substation("V4 Styles")


class Sub(SubtitleFormat):
    label = "MicroDVD"
    extensions = (".sub",)
    mime = "text/x-microdvd"
    aliases = ("microdvd",)
    start = re.compile(r"\s*\{ *\d+ *\} *\{ *\d+ *\}")
