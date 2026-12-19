"""Content-based detection: ask every registered format, strictest first (no libmagic)."""

import codecs
from typing import TYPE_CHECKING

from convertly_core.errors import InvalidInputError
from convertly_core.formats.base import FORMATS, TextFormat

if TYPE_CHECKING:
    from pathlib import Path

HEAD_SIZE = 4096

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
    except (
        ValueError,
        RecursionError,
    ):  # Unicode- and JSONDecodeError are ValueErrors; deep JSON recurses
        raise InvalidInputError(f"{path.name} is not valid {text_fmt.name}") from None
    return text_fmt.name


def _decode(data: bytes, encoding: str, fmt: type[TextFormat]) -> str:
    """Decode a text file for `check_text`, see `TextFormat.legacy_encodings`."""
    try:
        return data.decode(encoding)
    except UnicodeDecodeError:
        if fmt.legacy_encodings and encoding == "utf-8-sig":
            return data.decode("latin-1")
        raise
