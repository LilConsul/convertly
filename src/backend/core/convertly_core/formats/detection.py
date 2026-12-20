"""Content-based detection: ask every registered format, strictest first (no libmagic)."""

import codecs
import re
from typing import TYPE_CHECKING

from convertly_core.errors import InvalidInputError
from convertly_core.formats.base import FORMATS, TextFormat

if TYPE_CHECKING:
    from pathlib import Path

HEAD_SIZE = 4096
_MAX_DETAIL = 300

# Byte-order marks that make a file text, checked before any binary signature. UTF-32 comes
# first: its little-endian BOM starts with the UTF-16 one. (UTF-16's `FF FE` would
# otherwise look like an MP3 frame sync.)
_WIDE_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


def text_encoding(head: bytes) -> str:
    """The encoding to decode a text file with, chosen by its byte-order mark.

    Args:
        head: The first bytes of the file.

    Returns:
        ``utf-32`` or ``utf-16`` for those BOMs, otherwise ``utf-8-sig`` (UTF-8 with an
        optional BOM, which Notepad and Excel often write).
    """
    return next((enc for bom, enc in _WIDE_BOMS if head.startswith(bom)), "utf-8-sig")


# XML may name its encoding in its first line instead.
_XML_DECLARED = re.compile(rb"""<\?xml\s[^>]*?\bencoding\s*=\s*["']([A-Za-z][\w.\-]*)["']""")
# Printable ASCII. The backslash comes only in `\x41`, which exposes Python's escape codecs: before
# another character it would be an invalid escape, which they warn about.
_ASCII_PROBE = bytes(range(0x20, 0x7F)).replace(b"\\", b"") + rb"\x41"


def decode_text(data: bytes) -> str:
    """Decode a text file by its byte-order mark, its XML declaration, or as UTF-8.

    Raises:
        UnicodeDecodeError: If the content is not valid in that encoding.
    """
    encoding = text_encoding(data)
    if encoding == "utf-8-sig" and (declared := _XML_DECLARED.match(data)):
        encoding = _ascii_based(declared[1].decode("ascii")) or encoding
    return data.decode(encoding)


def _ascii_based(name: str) -> str | None:
    """`name` when it is a known encoding that can be the one the declaration is written in."""
    try:
        matches = _ASCII_PROBE.decode(name) == _ASCII_PROBE.decode("ascii")
    except LookupError, UnicodeError:
        return None
    return name if matches and codecs.lookup(name).name != "utf-8" else None


def _text_format_for(path: Path) -> type[TextFormat] | None:
    suffix = path.suffix.lower()
    for fmt in FORMATS.values():
        if issubclass(fmt, TextFormat) and suffix in fmt.extensions:
            return fmt
    return None


def detect_format(path: Path, *, check_text: bool = True) -> str:
    """Detect the format of a file.

    Binary formats are detected by content (every registered format's `sniff`, highest
    priority first), so a wrong or uppercase extension does not matter. Text formats are
    chosen by extension and confirmed with `check_text`.

    Args:
        path: The file to inspect.
        check_text: Confirm a text format by reading the whole file. Without it only the first
            `HEAD_SIZE` bytes are read, which is enough for a quick guess (tab completion).

    Returns:
        The canonical format name.

    Raises:
        InvalidInputError: If the file is empty, unrecognized, or not valid for its text format.
    """
    with path.open("rb") as fh:
        head = fh.read(HEAD_SIZE)
    if not head:
        raise InvalidInputError(f"{path.name} is empty")

    encoding = text_encoding(head)
    if encoding == "utf-8-sig":  # a UTF-16/32 BOM means text: skip binary signatures
        for fmt in sorted(FORMATS.values(), key=lambda f: -f.priority):  # stable for ties
            if fmt.sniff(head, path):  # TextFormat.sniff is always False
                return fmt.name

    text_fmt = _text_format_for(path)
    if text_fmt is None:
        raise InvalidInputError(f"Cannot tell what kind of file {path.name} is")
    if not check_text:
        return text_fmt.name
    try:
        text_fmt.check_text(_decode(path.read_bytes(), encoding, text_fmt))
    except RecursionError:
        raise InvalidInputError(f"{path.name} is nested too deeply") from None
    except ValueError as exc:  # Unicode- and JSONDecodeError are ValueErrors
        detail = " ".join(str(exc).split())[:_MAX_DETAIL]
        raise InvalidInputError(f"{path.name} is not valid {text_fmt.name}: {detail}") from None
    return text_fmt.name


def _decode(data: bytes, encoding: str, fmt: type[TextFormat]) -> str:
    """Decode a text file for `check_text`, see `TextFormat.legacy_encodings`."""
    try:
        return decode_text(data)
    except UnicodeDecodeError:
        if fmt.legacy_encodings and encoding == "utf-8-sig":
            return data.decode("latin-1")
        raise
