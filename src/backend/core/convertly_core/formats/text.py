"""Plain-text formats, recognised by extension and confirmed by content."""

import json
from typing import override

from convertly_core.formats.base import TextFormat


class Csv(TextFormat):
    """Comma-separated values."""

    extensions = (".csv",)
    mime = "text/csv"


class Json(TextFormat):
    """JSON document; must parse."""

    extensions = (".json",)
    mime = "application/json"

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        json.loads(text)


class Md(TextFormat):
    """Markdown."""

    extensions = (".md", ".markdown")
    mime = "text/markdown"
    aliases = ("markdown",)


class Html(TextFormat):
    """HTML document."""

    extensions = (".html", ".htm")
    mime = "text/html"
    aliases = ("htm",)


class Txt(TextFormat):
    """Plain text."""

    extensions = (".txt",)
    mime = "text/plain"
