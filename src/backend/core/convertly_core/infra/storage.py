"""Where file contents live: content-addressed blobs behind a `Storage` interface.

Bytes are stored once per SHA-256 under ``blobs/ab/cd/<sha256>``; the records that point to
them (owner, name, expiry) live in Redis, not here. The API and the worker read and write
contents only through `Storage`, so `LocalStorage` can later be swapped for S3-compatible
storage. `Storage` is an abstract base class: an implementation that misses a method fails
when it is instantiated, not on the first call. Pure Python: no web or queue imports.
"""

import hashlib
import os
import re
import shutil
import uuid
from abc import ABC, abstractmethod
from typing import IO, TYPE_CHECKING, Final, override

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
CHUNK_SIZE: Final = 1024 * 1024


def sha256_file(path: Path) -> str:
    """The hex SHA-256 of a file, read in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _mtime(path: Path) -> float | None:
    """`path`'s mtime in epoch seconds, or None when it vanished meanwhile (a rename, a delete)."""
    try:
        return path.stat().st_mtime
    except FileNotFoundError:
        return None


class Storage(ABC):
    """Content-addressed file storage shared by the API and the worker."""

    @abstractmethod
    def temp_path(self, suffix: str = "") -> Path:
        """A new, unused path to stage a file in before `save_file`."""

    @abstractmethod
    def work_dir(self, name: str) -> Path:
        """A directory for one job's outputs, created if missing."""

    @abstractmethod
    def save_file(self, staged: Path, sha256: str) -> bool:
        """Move a staged file into the blob for `sha256` (the caller computed the hash).

        Returns True when it moved the file. When the blob is already stored it returns False
        and leaves `staged` where it is: the scheduler may delete that blob until its reference
        is taken, so the caller keeps the copy until then and calls `finish_save`.
        """

    @abstractmethod
    def finish_save(self, staged: Path, sha256: str) -> None:
        """After the blob's reference is taken: put `staged` in place if the blob is missing.

        Then `staged` is gone either way. Does nothing when `save_file` already moved it.
        """

    @abstractmethod
    def path(self, sha256: str) -> Path:
        """A local path to read the blob from."""

    @abstractmethod
    def open(self, sha256: str) -> IO[bytes]:
        """Open the blob for reading."""

    @abstractmethod
    def exists(self, sha256: str) -> bool:
        """Whether the blob is stored."""

    @abstractmethod
    def delete(self, sha256: str) -> None:
        """Remove the blob; a missing blob is not an error."""

    @abstractmethod
    def detach(self, sha256: str) -> Path | None:
        """Move the blob out to a new staged path and return it; None when it is not stored.

        The staged file counts as new (its mtime is now), so the stale temp sweep leaves it
        alone until the grace has passed. A blob that turns out to be needed again goes back
        with `finish_save`.
        """

    @abstractmethod
    def free_space(self) -> int:
        """Bytes free for new blobs."""

    @abstractmethod
    def blob_paths(self) -> Iterator[tuple[str, float]]:
        """Every stored blob as ``(sha256, mtime)``, mtime in epoch seconds."""

    @abstractmethod
    def work_dirs(self) -> Iterator[tuple[str, float]]:
        """Every work directory as ``(name, mtime)``, mtime in epoch seconds."""

    @abstractmethod
    def remove_work_dir(self, name: str) -> None:
        """Remove a work directory and its contents; a missing one is not an error."""

    @abstractmethod
    def stale_temp_files(self, older_than: float) -> Iterator[Path]:
        """Staged files last modified before `older_than` (epoch seconds)."""


class LocalStorage(Storage):
    """`Storage` on a local directory (``STORAGE_DIR``): ``blobs/``, ``tmp/`` and ``work/``.

    Staged files and work directories are on the same filesystem as the blobs, so moving
    them into place is an atomic rename: two parallel saves of the same content end with
    one blob and no error, and a reader never sees a half-written blob.
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    @override
    def temp_path(self, suffix: str = "") -> Path:
        tmp = self.root / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        return tmp / f"{uuid.uuid4().hex}{suffix}"

    @override
    def work_dir(self, name: str) -> Path:
        work = self._work_path(name)
        work.mkdir(parents=True, exist_ok=True)
        return work

    def _work_path(self, name: str) -> Path:
        if not _NAME.match(name):
            raise ValueError(f"Invalid work dir name {name!r}")
        return self.root / "work" / name

    @override
    def save_file(self, staged: Path, sha256: str) -> bool:
        dest = self.path(sha256)
        if dest.exists():
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        staged.replace(dest)
        return True

    @override
    def finish_save(self, staged: Path, sha256: str) -> None:
        if not staged.exists():
            return
        self.save_file(staged, sha256)
        staged.unlink(missing_ok=True)

    @override
    def path(self, sha256: str) -> Path:
        if not _SHA256.match(sha256):
            raise ValueError("Expected a lowercase hex sha256 digest")
        return self.root / "blobs" / sha256[:2] / sha256[2:4] / sha256

    @override
    def open(self, sha256: str) -> IO[bytes]:
        return self.path(sha256).open("rb")

    @override
    def exists(self, sha256: str) -> bool:
        return self.path(sha256).is_file()

    @override
    def delete(self, sha256: str) -> None:
        self.path(sha256).unlink(missing_ok=True)

    @override
    def detach(self, sha256: str) -> Path | None:
        source = self.path(sha256)
        detached = self.temp_path()
        try:
            # A rename keeps the mtime: renew it first, so the staged file is never stale.
            os.utime(source)
            source.replace(detached)
        except FileNotFoundError:
            return None
        return detached

    @override
    def free_space(self) -> int:
        self.root.mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(self.root).free

    @override
    def blob_paths(self) -> Iterator[tuple[str, float]]:
        for blob in (self.root / "blobs").glob("*/*/*"):
            sha = blob.name
            if _SHA256.match(sha) and blob == self.path(sha) and blob.is_file():
                mtime = _mtime(blob)
                if mtime is not None:
                    yield sha, mtime

    @override
    def work_dirs(self) -> Iterator[tuple[str, float]]:
        work = self.root / "work"
        if not work.is_dir():
            return
        for entry in work.iterdir():
            if _NAME.match(entry.name) and entry.is_dir():
                mtime = _mtime(entry)
                if mtime is not None:
                    yield entry.name, mtime

    @override
    def remove_work_dir(self, name: str) -> None:
        shutil.rmtree(self._work_path(name), ignore_errors=True)

    @override
    def stale_temp_files(self, older_than: float) -> Iterator[Path]:
        tmp = self.root / "tmp"
        if not tmp.is_dir():
            return
        for entry in tmp.iterdir():
            mtime = _mtime(entry) if entry.is_file() else None
            if mtime is not None and mtime < older_than:
                yield entry
