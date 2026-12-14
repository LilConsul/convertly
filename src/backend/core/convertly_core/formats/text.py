"""Plain-text formats, recognized by extension and confirmed by content."""

import json
from typing import override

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
