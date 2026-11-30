"""Known formats: canonical names, aliases, extensions, MIME types."""

from dataclasses import dataclass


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
TEXT_BY_EXTENSION: dict[str, str] = {
    ext: f.name for f in _CATALOG if f.text for ext in f.extensions
}


def normalize_format(value: str) -> str:
    """Canonical format name for `value` (case, whitespace and aliases ignored)."""
    key = value.strip().lower()
    try:
        return _LOOKUP[key]
    except KeyError:
        raise ValueError(f"Unknown format {value!r}") from None
