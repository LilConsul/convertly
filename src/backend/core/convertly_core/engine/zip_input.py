"""Zip input safety inspection and extraction."""

import copy
import posixpath
import re
import zipfile
import zlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from convertly_core.errors import (
    InvalidInputError,
    UnpackErrorCode,
    ZipTooLargeError,
    ZipUnsafeError,
)

if TYPE_CHECKING:
    from pathlib import Path

RATIO_MIN_SIZE: Final = 1 << 20
JUNK_NAMES: Final = frozenset({".DS_Store", "Thumbs.db"})
CHUNK_SIZE: Final = 64 * 1024


_S_IFMT: Final = 0o170000
_S_IFLNK: Final = 0o120000


@dataclass(frozen=True, slots=True)
class ZipEntry:
    """A usable zip entry ready for extraction."""

    index: int
    path: str
    size: int
    info: zipfile.ZipInfo


@dataclass(frozen=True, slots=True)
class ZipListing:
    """The result of inspecting a zip archive for usable and skipped entries."""

    entries: list[ZipEntry]
    skipped: list[tuple[str, UnpackErrorCode, str]]


def open_zip(path: Path) -> zipfile.ZipFile:
    """Open a zip archive, mapping format errors to InvalidInputError."""
    try:
        return zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile as exc:
        raise InvalidInputError("The archive is not a valid zip file") from exc
    except UnicodeDecodeError as exc:  # an entry name flagged UTF-8 that is not
        raise InvalidInputError("The archive has an entry name that is not valid UTF-8") from exc


def _entry_name(raw: str) -> str:
    """The entry's name with ``/`` between folders: old Windows tools write a backslash."""
    return raw.replace("\\", "/")


def _check_path_safety(name: str) -> None:
    """Refuse an entry name that would escape the folder it is extracted into.

    `name` uses ``/`` between folders (`_entry_name`), so a parent reference written with
    backslashes is caught too.
    """
    if "\x00" in name:
        raise ZipUnsafeError(f"Zip entry {name!r} contains a NUL character")
    if name.startswith("/"):
        raise ZipUnsafeError(f"Zip entry {name!r} is an absolute path")
    parts = name.split("/")
    if parts and re.match(r"^[A-Za-z]:", parts[0]):
        raise ZipUnsafeError(f"Zip entry {name!r} starts with a drive letter")
    if any(part == ".." for part in parts):
        raise ZipUnsafeError(f"Zip entry {name!r} contains parent directory reference '..'")


def _is_junk(raw: str) -> bool:
    """Check if the entry is metadata junk that should be dropped silently."""
    parts = raw.split("/")
    if any(part == "__MACOSX" for part in parts):
        return True
    non_empty = [p for p in parts if p]
    return bool(non_empty and non_empty[-1] in JUNK_NAMES)


def _skip_reason(info: zipfile.ZipInfo, raw_name: str, norm_path: str) -> str | None:
    """Why the entry cannot become a file, or None when it can (a folder is dropped before)."""
    # A file entry that names the folder itself ("." or "./.") has no file name
    if norm_path == ".":
        return f"{raw_name} has no file name"
    # Symlink check (POSIX S_IFLNK)
    if (info.external_attr >> 16) & _S_IFMT == _S_IFLNK:
        return f"{norm_path} is a symbolic link"
    if info.flag_bits & 0x1:
        return f"{norm_path} is encrypted"
    return None


def list_entries(
    zf: zipfile.ZipFile,
    *,
    targets: int,
    max_items: int,
    max_total: int,
    max_ratio: int,
) -> ZipListing:
    """Inspect and validate zip archive entries for safety, ratio bombs, and item limits."""
    entries: list[ZipEntry] = []
    skipped: list[tuple[str, UnpackErrorCode, str]] = []

    for idx, info in enumerate(zf.infolist()):
        raw_name = _entry_name(info.orig_filename)
        _check_path_safety(raw_name)

        # Junk and folders are no files: a folder's files are entries of their own.
        if _is_junk(raw_name) or raw_name.endswith("/"):
            continue

        norm_path = posixpath.normpath(raw_name)

        if (reason := _skip_reason(info, raw_name, norm_path)) is not None:
            skipped.append((norm_path, UnpackErrorCode.SKIPPED, reason))
            continue

        # Compression ratio check on entries of 1 MiB or more
        if info.file_size >= RATIO_MIN_SIZE:
            compressed = max(info.compress_size, 1)
            if info.file_size > max_ratio * compressed:
                raise ZipTooLargeError(
                    f"Zip entry {norm_path!r} exceeds compression ratio limit of {max_ratio}x"
                )

        entries.append(ZipEntry(index=idx, path=norm_path, size=info.file_size, info=info))

    # Each skipped entry is a row of the batch's unpack errors: they count like items, so a zip
    # of many unusable entries cannot grow the batch without bound.
    rows = len(entries) * targets + len(skipped)
    if rows > max_items:
        raise ZipTooLargeError(
            f"Batch would create {rows} items and errors, exceeding the limit of {max_items}"
        )

    total_size = sum(e.size for e in entries)
    if total_size > max_total:
        raise ZipTooLargeError(
            f"Total uncompressed size ({total_size} bytes) exceeds limit of {max_total} bytes"
        )

    return ZipListing(entries=entries, skipped=skipped)


def extract_entry(zf: zipfile.ZipFile, entry: ZipEntry, dest: Path) -> int:
    """Stream one entry to `dest`, never past the size it declared; the bytes written.

    The declared sizes were checked against the zip's limit by `list_entries`, so holding each
    entry to its own keeps the whole zip within it.

    Raises:
        ZipTooLargeError: The entry holds more bytes than it declared (`dest` is removed).
        InvalidInputError: The entry's data cannot be read.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    success = False
    # Copy info and set file_size large so zipfile doesn't truncate before we can count real bytes
    info = copy.copy(entry.info)
    info.file_size = 1 << 40
    try:
        try:
            with zf.open(info, "r") as src_f, dest.open("wb") as dst_f:
                while chunk := src_f.read(CHUNK_SIZE):
                    written += len(chunk)
                    if written > entry.size:
                        raise ZipTooLargeError(
                            f"Zip entry {entry.path!r} exceeded its declared size ({entry.size} bytes)"
                        )
                    dst_f.write(chunk)
            success = True
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
            raise InvalidInputError(f"Cannot read {entry.path}: {exc}") from exc
    finally:
        if not success:
            dest.unlink(missing_ok=True)
    return written
