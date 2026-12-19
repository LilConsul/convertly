"""Text formats, recognized by extension and confirmed by content.

Parsers other than `json` are imported only when a file is checked: tab completion imports this
module on every Tab.
"""

import json
import re
from typing import TYPE_CHECKING, override

from convertly_core.formats.base import TextFormat

if TYPE_CHECKING:
    from pathlib import Path


class Csv(TextFormat):
    extensions = (".csv",)
    mime = "text/csv"
    any_encoding = True


class Tsv(TextFormat):
    extensions = (".tsv", ".tab")
    mime = "text/tab-separated-values"
    any_encoding = True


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
