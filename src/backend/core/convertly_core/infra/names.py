"""Display names of stored files: the API sanitizes an upload's name, the worker a zip entry's."""

import re
import unicodedata
from typing import Final

MAX_NAME_LENGTH: Final = 255

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_RESERVED_CHARS = re.compile(r'[<>:"|?*]')
_WINDOWS_RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$", re.IGNORECASE)


def sanitize_filename(raw: str) -> str:
    """A safe display name: no directories, control or reserved characters, or device names.

    The name is metadata only (shown, and used for the download's file name); files are
    stored under their hash, never under this name.
    """
    name = unicodedata.normalize("NFC", raw).replace("\\", "/").rsplit("/", 1)[-1]
    name = _CONTROL.sub("", name)
    name = _RESERVED_CHARS.sub("_", name).strip().lstrip(".").strip()
    if not name:
        return "file"
    if _WINDOWS_RESERVED.match(name):
        name = f"_{name}"
    if len(name) > MAX_NAME_LENGTH:
        stem, dot, suffix = name.rpartition(".")
        if dot and len(suffix) < 16:  # noqa: PLR2004 - keep a plausible extension
            name = f"{stem[: MAX_NAME_LENGTH - len(suffix) - 1]}.{suffix}"
        else:
            name = name[:MAX_NAME_LENGTH]
    return name


def sanitize_entry_path(raw: str) -> str:
    """A zip entry's path as a display name: every segment sanitized, the folders kept.

    A path longer than `MAX_NAME_LENGTH` once sanitized keeps only its file name.
    """
    segments = [sanitize_filename(segment) for segment in raw.split("/") if segment]
    if not segments:
        return "file"
    path = "/".join(segments)
    return path if len(path) <= MAX_NAME_LENGTH else segments[-1]
