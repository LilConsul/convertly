"""Format base classes. Every concrete subclass registers itself on definition.

Adding a format is one class: give it extensions and a MIME type, then either `magic`
prefixes or a custom `sniff()`. Text formats subclass `TextFormat` and are recognised by
extension, confirmed by `check_text()`.
"""

from pathlib import Path
from typing import Any, ClassVar

FORMATS: dict[str, type[Format]] = {}
"""Canonical name -> format class, in registration order."""
_lookup: dict[str, str] = {}
"""Name or alias -> canonical name."""


class Format:
    name: ClassVar[str]
    """Canonical name. Defaults to the lowercased class name."""
    extensions: ClassVar[tuple[str, ...]] = ()
    mime: ClassVar[str] = "application/octet-stream"
    aliases: ClassVar[tuple[str, ...]] = ()
    compressed: ClassVar[bool] = True
    """Already compressed (stored as-is when zipped)."""
    text: ClassVar[bool] = False
    magic: ClassVar[tuple[bytes, ...]] = ()
    """File prefixes that identify the format."""
    priority: ClassVar[int] = 10
    """Detection order, highest first. Lower it for loose checks (ZIP containers, MP3 sync)."""

    def __init_subclass__(cls, abstract: bool = False, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if abstract:
            return
        cls.name = cls.__dict__.get("name", cls.__name__.lower())
        keys = (cls.name, *cls.aliases)
        taken = [k for k in keys if k in _lookup]
        if taken:
            raise ValueError(f"Format {cls.__name__} reuses registered names: {taken}")
        FORMATS[cls.name] = cls
        _lookup.update(dict.fromkeys(keys, cls.name))

    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        """True if the first bytes of `path` (`head`) are this format."""
        return any(head.startswith(m) for m in cls.magic)


class TextFormat(Format, abstract=True):
    """Recognised by extension; content must be UTF-8 and pass `check_text`."""

    compressed = False
    text = True

    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return False

    @classmethod
    def check_text(cls, text: str) -> None:
        """Raise ValueError if `text` is not valid for this format."""


def normalize_format(value: str) -> str:
    """Canonical format name for `value` (case, whitespace and aliases ignored)."""
    try:
        return _lookup[value.strip().lower()]
    except KeyError:
        raise ValueError(f"Unknown format {value!r}") from None
