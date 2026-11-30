"""Format catalog and content-based detection (no libmagic)."""

import json
import zipfile
from dataclasses import dataclass
from pathlib import Path

from convertly_core.errors import InvalidInput


@dataclass(frozen=True)
class Format:
    name: str
    extensions: tuple[str, ...]
    mime: str
    aliases: tuple[str, ...] = ()
    compressed: bool = True
    text: bool = False


_CATALOG = [
    Format("png", (".png",), "image/png"),
    Format("jpg", (".jpg", ".jpeg", ".jpe"), "image/jpeg", aliases=("jpeg", "jpe")),
    Format("gif", (".gif",), "image/gif"),
    Format("bmp", (".bmp",), "image/bmp"),
    Format("tiff", (".tiff", ".tif"), "image/tiff", aliases=("tif",)),
    Format("webp", (".webp",), "image/webp"),
    Format("pdf", (".pdf",), "application/pdf"),
    Format(
        "docx",
        (".docx",),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
    Format("xlsx", (".xlsx",), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    Format("odt", (".odt",), "application/vnd.oasis.opendocument.text"),
    Format("mp4", (".mp4",), "video/mp4"),
    Format("mkv", (".mkv",), "video/x-matroska"),
    Format("webm", (".webm",), "video/webm"),
    Format("mp3", (".mp3",), "audio/mpeg"),
    Format("wav", (".wav",), "audio/wav", compressed=False),
    Format("ogg", (".ogg",), "audio/ogg"),
    Format("flac", (".flac",), "audio/flac"),
    Format("csv", (".csv",), "text/csv", compressed=False, text=True),
    Format("json", (".json",), "application/json", compressed=False, text=True),
    Format("md", (".md", ".markdown"), "text/markdown", ("markdown",), compressed=False, text=True),
    Format("html", (".html", ".htm"), "text/html", aliases=("htm",), compressed=False, text=True),
    Format("txt", (".txt",), "text/plain", compressed=False, text=True),
]

FORMATS: dict[str, Format] = {f.name: f for f in _CATALOG}
_LOOKUP: dict[str, str] = {key: f.name for f in _CATALOG for key in (f.name, *f.aliases)}
_TEXT_BY_EXT: dict[str, str] = {ext: f.name for f in _CATALOG if f.text for ext in f.extensions}

_ODT_MIME = "application/vnd.oasis.opendocument.text"


def normalize_format(value: str) -> str:
    """Canonical format name for `value` (case, whitespace and aliases ignored)."""
    key = value.strip().lower()
    try:
        return _LOOKUP[key]
    except KeyError:
        raise ValueError(f"Unknown format {value!r}") from None


def _sniff_binary(head: bytes, path: Path) -> str | None:
    starts = (
        (b"\x89PNG\r\n\x1a\n", "png"),
        (b"\xff\xd8\xff", "jpg"),
        (b"GIF87a", "gif"),
        (b"GIF89a", "gif"),
        (b"II*\x00", "tiff"),
        (b"MM\x00*", "tiff"),
        (b"%PDF-", "pdf"),
        (b"OggS", "ogg"),
        (b"fLaC", "flac"),
        (b"ID3", "mp3"),
    )
    for sig, name in starts:
        if head.startswith(sig):
            return name
    if head.startswith(b"BM") and head[6:10] == b"\x00\x00\x00\x00":
        return "bmp"
    if head.startswith(b"RIFF"):
        return {b"WEBP": "webp", b"WAVE": "wav"}.get(head[8:12])
    if head[4:8] == b"ftyp":
        return "mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm" if b"webm" in head else "mkv"
    if len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0:
        return "mp3"
    if head.startswith(b"PK\x03\x04"):
        return _sniff_zip(path)
    return None


def _sniff_zip(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if "word/document.xml" in names:
                return "docx"
            if "xl/workbook.xml" in names:
                return "xlsx"
            if "mimetype" in names and z.read("mimetype").decode(errors="replace") == _ODT_MIME:
                return "odt"
    except zipfile.BadZipFile:
        pass
    raise InvalidInput(t"{path.name} is a zip archive of an unsupported kind")


def detect_format(path: Path) -> str:
    """Detect the format of `path` by content; text formats by extension plus a sanity check."""
    with path.open("rb") as fh:
        head = fh.read(4096)
    if not head:
        raise InvalidInput(t"{path.name} is empty")
    if (found := _sniff_binary(head, path)) is not None:
        return found
    name = _TEXT_BY_EXT.get(path.suffix.lower())
    if name is None:
        raise InvalidInput(t"Cannot tell what kind of file {path.name} is")
    try:
        text = path.read_bytes().decode("utf-8")
        if name == "json":
            json.loads(text)
    except UnicodeDecodeError, json.JSONDecodeError:
        raise InvalidInput(t"{path.name} is not valid {name}") from None
    return name
