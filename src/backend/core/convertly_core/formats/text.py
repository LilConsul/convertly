"""Text formats, recognized by extension and confirmed by content.

Parsers other than `json` are imported only when a file is checked: tab completion imports this
module on every Tab.
"""

import json
import re
from typing import TYPE_CHECKING, ClassVar, override

from convertly_core.formats.base import TextFormat

if TYPE_CHECKING:
    from pathlib import Path


class Csv(TextFormat):
    extensions = (".csv",)
    mime = "text/csv"
    legacy_encodings = True


class Tsv(TextFormat):
    extensions = (".tsv", ".tab")
    mime = "text/tab-separated-values"
    legacy_encodings = True


class Json(TextFormat):
    extensions = (".json",)
    mime = "application/json"

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        json.loads(text)


class Jsonl(TextFormat):
    label = "JSON Lines"
    extensions = (".jsonl", ".ndjson")
    mime = "application/x-ndjson"
    aliases = ("ndjson",)

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        for raw_line in text.split("\n"):  # not splitlines(): U+2028/2029/0085 are legal in strings
            line = raw_line.strip()
            if not line:
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError("JSON Lines entries must be JSON objects")  # noqa: TRY004


class Yaml(TextFormat):
    extensions = (".yaml", ".yml")
    mime = "application/yaml"
    aliases = ("yml",)

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        from convertly_core.formats.parsing import parse_yaml

        try:
            parse_yaml(text)
        except ModuleNotFoundError:
            return  # without PyYAML the converter cannot run, and says what to install


class Toml(TextFormat):
    extensions = (".toml",)
    mime = "application/toml"

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        import tomllib

        tomllib.loads(text)


class Xml(TextFormat):
    extensions = (".xml",)
    mime = "application/xml"

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        from convertly_core.formats.parsing import check_xml

        check_xml(text)


_PLIST_DOCTYPE = re.compile(rb"(?:\xef\xbb\xbf)?\s*(?:<\?xml[^>]*\?>\s*)?<!DOCTYPE\s+plist\b")


class Plist(TextFormat):
    """An Apple property list. Binary ones and XML with its doctype are told by content."""

    label = "Property list"
    extensions = (".plist",)
    mime = "application/x-plist"
    magic = (b"bplist00",)

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(cls.magic) or _PLIST_DOCTYPE.match(head) is not None

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        from convertly_core.formats.parsing import parse_plist

        parse_plist(text)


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


class Rtf(TextFormat):
    extensions = (".rtf",)
    mime = "application/rtf"
    legacy_encodings = True

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        if not re.match(r"\s*\{\\rtf\d", text):
            raise ValueError("Missing RTF header")


class Rst(TextFormat):
    label = "reStructuredText"
    extensions = (".rst",)
    mime = "text/x-rst"
    aliases = ("restructuredtext",)


class Tex(TextFormat):
    label = "LaTeX"
    extensions = (".tex",)
    mime = "application/x-tex"
    aliases = ("latex",)


class Org(TextFormat):
    label = "Org mode"
    extensions = (".org",)
    mime = "text/org"


class Adoc(TextFormat):
    label = "AsciiDoc"
    extensions = (".adoc", ".asciidoc")
    mime = "text/asciidoc"
    aliases = ("asciidoc",)


class Ipynb(TextFormat):
    label = "Jupyter notebook"
    extensions = (".ipynb",)
    mime = "application/x-ipynb+json"

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        notebook = json.loads(text)
        if not isinstance(notebook, dict) or not isinstance(notebook.get("nbformat"), int):
            raise ValueError("Missing notebook format version")  # noqa: TRY004


class Mediawiki(TextFormat):
    label = "MediaWiki"
    extensions = (".mediawiki", ".wiki")
    mime = "text/x-mediawiki"
    aliases = ("wiki",)


class Fb2(TextFormat):
    label = "FictionBook"
    extensions = (".fb2",)
    mime = "application/x-fictionbook+xml"

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        if re.search(r"<(?:[\w.-]+:)?FictionBook[\s>]", text) is None:
            raise ValueError("Missing FictionBook root element")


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
