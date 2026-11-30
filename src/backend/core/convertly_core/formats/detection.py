"""Content-based detection: ask every registered format, strictest first (no libmagic)."""

from pathlib import Path

from convertly_core.errors import InvalidInput
from convertly_core.formats.base import FORMATS

HEAD_SIZE = 4096


def detect_format(path: Path) -> str:
    """Canonical format of `path`: binary formats by content, text formats by extension."""
    with path.open("rb") as fh:
        head = fh.read(HEAD_SIZE)
    if not head:
        raise InvalidInput(t"{path.name} is empty")

    for fmt in sorted(FORMATS.values(), key=lambda f: -f.priority):  # stable: ties keep order
        if not fmt.text and fmt.sniff(head, path):
            return fmt.name

    suffix = path.suffix.lower()
    fmt = next((f for f in FORMATS.values() if f.text and suffix in f.extensions), None)
    if fmt is None:
        raise InvalidInput(t"Cannot tell what kind of file {path.name} is")
    try:
        fmt.check_text(path.read_bytes().decode("utf-8"))
    except ValueError:  # UnicodeDecodeError and JSONDecodeError are ValueErrors too
        raise InvalidInput(t"{path.name} is not valid {fmt.name}") from None
    return fmt.name
