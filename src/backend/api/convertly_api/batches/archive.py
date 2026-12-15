"""A batch's succeeded results as one zip, written while it is sent.

The zip is never stored: `stream_zip` writes it entry by entry into a sink and hands out what
each write produced, so memory stays at one chunk whatever the batch's size. Starlette runs the
synchronous generator in a worker thread. Because nothing exists before the response starts,
the archive has no ``ETag`` and no ``Range`` support (the one exception to the file downloads).
"""

import io
import logging
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final, override

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

CHUNK: Final = 1024 * 1024


def unique_names(names: Iterable[str]) -> list[str]:
    """`names` with clashes renamed ``a (2).webp``, ``a (3).webp``; case is ignored (Windows)."""
    seen: set[str] = set()
    unique: list[str] = []
    for name in names:
        path = PurePosixPath(name)
        candidate, n = name, 1
        while candidate.lower() in seen:
            n += 1
            candidate = str(path.with_name(f"{path.stem} ({n}){path.suffix}"))
        seen.add(candidate.lower())
        unique.append(candidate)
    return unique


@dataclass(frozen=True, slots=True)
class Entry:
    """One result in the archive: its name there, its blob and its file id (for the logs)."""

    name: str
    sha256: str
    size: int
    file_id: str


class _Sink(io.RawIOBase):
    """A write-only, unseekable stream that keeps what was written until it is taken."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []

    @override
    def writable(self) -> bool:
        return True

    @override
    def write(self, data: object) -> int:
        chunk = bytes(data)  # ty: ignore[invalid-argument-type] - zipfile writes bytes-likes
        self._parts.append(chunk)
        return len(chunk)

    def take(self) -> bytes:
        data, self._parts = b"".join(self._parts), []
        return data


def stream_zip(entries: list[Entry], storage: Storage) -> Iterator[bytes]:
    """The zip of `entries`, stored uncompressed (results are mostly compressed already).

    An entry whose blob is gone when its turn comes is left out and logged by file id.
    """
    sink = _Sink()
    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        for entry in entries:
            try:
                source = storage.open(entry.sha256)
            except FileNotFoundError:
                logger.warning(f"Result {entry.file_id} left out of an archive: its blob is gone")
                continue
            info = zipfile.ZipInfo(entry.name)
            info.file_size = entry.size
            with source, zf.open(info, "w", force_zip64=entry.size > zipfile.ZIP64_LIMIT) as out:
                while chunk := source.read(CHUNK):
                    out.write(chunk)
                    yield sink.take()
            yield sink.take()
    yield sink.take()
