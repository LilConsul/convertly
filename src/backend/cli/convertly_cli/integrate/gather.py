"""One right-click on many files: hand them over to one process.

Explorer starts one process per selected file. Each writes its file's path to a spool folder, then
tries that folder's lock. The process that gets it takes every path; the others have nothing to do.

Standard library only: this runs in every one of those processes, before the app is imported.
"""

import contextlib
import os
import sys
import time
from typing import TYPE_CHECKING

from convertly_cli.completion.cache import cache_dir

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

QUIET = 0.5  # seconds without a new file that end a click
LIMIT = 10.0  # seconds a process waits for more files at most, in all
STALE = 60.0  # seconds after which a path is a crash's leftover, not part of this click
RETRY = 1.5  # seconds a file in use is tried again, from its first failure
LOCK_NAME = "lock"

_POLL = 0.02
_SUFFIX = ".path"

if sys.platform == "win32":
    import msvcrt

    def _acquire(fd: int) -> bool:
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except PermissionError:  # how Windows says that another process has it
            return False
        return True

    def _release(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _acquire(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def _release(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


def gather(name: str, file: str) -> list[str]:
    """The files this process must convert for the menu entry `name`, after handing over `file`.

    Empty when another process has them. Just `file` when it could not be handed over.
    """
    folder = cache_dir() / "clicks" / name
    try:
        own, handed_over_at = _spool(folder, file)
    except OSError:
        return [file]
    taken: dict[str, str] = {}
    try:
        # Measured from our own file, so a computer that slept since the click drops nothing of it.
        given_up = _collect(folder, taken, quiet=QUIET, limit=LIMIT, oldest=handed_over_at - STALE)
        missing = own.name in given_up
    except OSError:
        missing = own.name not in taken
    if missing and _take_back(own):
        taken[own.name] = file
    return list(taken.values())


def hand_over(folder: Path, file: str) -> None:
    """Leave `file` in `folder` for whichever process collects it."""
    _spool(folder, file)


def collect(
    folder: Path, *, quiet: float = QUIET, limit: float = LIMIT, stale: float = STALE
) -> list[str]:
    """The files this process must convert, in arrival order; empty when another process has them.

    It waits until no file arrived for `quiet` seconds, `limit` at most, and drops files handed
    over more than `stale` seconds ago.
    """
    taken: dict[str, str] = {}
    try:
        _collect(folder, taken, quiet=quiet, limit=limit, oldest=time.time() - stale)
    except OSError:
        if not taken:
            raise
    return list(taken.values())


def _spool(folder: Path, file: str) -> tuple[Path, float]:
    """Write `file` to a new spool file, complete from the moment it appears; return it and its time."""
    folder.mkdir(parents=True, exist_ok=True)
    # The time sorts the files by arrival; the process id keeps two of the same moment apart.
    path = folder / f"{time.time_ns():020d}-{os.getpid()}{_SUFFIX}"
    draft = path.with_suffix(".tmp")
    try:
        # A file name may hold lone surrogates, which strict UTF-8 refuses.
        draft.write_bytes(file.encode("utf-8", "surrogatepass"))
        written_at = draft.stat().st_mtime
        draft.replace(path)
    except OSError:
        with contextlib.suppress(OSError):
            draft.unlink()
        raise
    return path, written_at


def _collect(
    folder: Path, taken: dict[str, str], *, quiet: float, limit: float, oldest: float
) -> set[str]:
    """Add to `taken` (spool file name to path) every file this process must convert.

    A process that finds the lock held leaves its file behind, so whoever releases the lock has to
    look again: a file handed over before the release is seen then, and one handed over later finds
    the lock free.

    Returns:
        The names of the spool files whose path could not be read.

    Raises:
        OSError: the folder or the lock failed. `taken` still holds what was taken before.
    """
    deadline = time.monotonic() + limit
    failed_at: dict[str, float] = {}
    given_up: set[str] = set()
    while _waiting(folder, oldest) - taken.keys() - given_up:
        with _try_lock(folder) as locked:
            if not locked:
                break
            _wait_until_quiet(folder, quiet, deadline)
            if _take_all(folder, taken, failed_at, given_up, oldest):
                time.sleep(_POLL)
    return given_up


@contextlib.contextmanager
def _try_lock(folder: Path) -> Generator[bool]:
    """Hold the folder's lock, or yield False when another process has it.

    The system drops the lock when its holder dies, so the file itself means nothing. It is never
    deleted: two processes could then each lock a file of that name.
    """
    fd = os.open(folder / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if not _acquire(fd):
            yield False
            return
        try:
            yield True
        finally:
            _release(fd)  # closing would do, but Windows does not promise to do it at once
    finally:
        os.close(fd)


def try_hold(path: Path) -> int | None:
    """Open and lock `path`: the open descriptor, or None while another holder has it.

    The system drops the lock when its holder dies, so a lock that is free means its holder is gone.
    """
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if _acquire(fd):
            return fd
    except BaseException:
        os.close(fd)
        raise
    os.close(fd)
    return None


def let_go(fd: int) -> None:
    """Release and close a lock `try_hold` took."""
    with contextlib.suppress(OSError):
        _release(fd)
    os.close(fd)


@contextlib.contextmanager
def held(path: Path, *, limit: float) -> Generator[bool]:
    """Hold the lock `path`, waiting up to `limit` seconds for it; yields whether it is held."""
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + limit
    while (fd := try_hold(path)) is None:
        if time.monotonic() >= deadline:
            yield False
            return
        time.sleep(_POLL * 5)
    try:
        yield True
    finally:
        let_go(fd)


def _wait_until_quiet(folder: Path, quiet: float, deadline: float) -> None:
    """Return once no file arrived for `quiet` seconds, or at the deadline."""
    seen = _spooled(folder)
    last_arrival = time.monotonic()
    while time.monotonic() < min(last_arrival + quiet, deadline):
        time.sleep(_POLL)
        now = _spooled(folder)
        if now - seen:
            last_arrival = time.monotonic()
        seen |= now


def _take_all(
    folder: Path,
    taken: dict[str, str],
    failed_at: dict[str, float],
    given_up: set[str],
    oldest: float,
) -> bool:
    """Move every spooled file into `taken`, drop the stale ones; return whether to try again soon.

    Needs the lock. A file is ours once it is deleted, so nobody can take it a second time. A virus
    scanner can keep one open for a moment, so each gets `RETRY` seconds from its first failure
    (kept in `failed_at`). After that its path is taken anyway: a repeat does no harm, since an
    existing output is never overwritten. One that cannot even be read goes to `given_up`.
    """
    again = False
    for name in sorted(_spooled(folder) - taken.keys() - given_up):
        path = folder / name
        if _is_stale(path, oldest):
            _drop(path)
            continue
        file = None
        try:
            file = path.read_bytes().decode("utf-8", "surrogatepass")
            path.unlink()
        except FileNotFoundError:  # its own process took it back
            continue
        except UnicodeDecodeError:  # no path in there to convert
            _drop(path)
            given_up.add(name)
            continue
        except OSError as error:
            now = time.monotonic()
            if now - failed_at.setdefault(name, now) < RETRY:
                again = True
                continue
            if file is None:
                _warn_unreadable(path, error)
                given_up.add(name)
                continue
        taken[name] = file
    return again


def _drop(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


def _warn_unreadable(path: Path, error: OSError) -> None:
    import logging  # slow to import, and almost never needed

    logging.getLogger(__name__).warning(f"could not read the handed-over file {path}: {error}")


def _take_back(own: Path) -> bool:
    """Whether this process must convert its own file after all, because collecting failed."""
    try:
        own.unlink()
    except FileNotFoundError:
        return not own.parent.is_dir()  # taken by another process, unless the whole folder is gone
    except OSError:
        return True  # better converted twice than not at all
    return True


def _waiting(folder: Path, oldest: float) -> set[str]:
    return {name for name in _spooled(folder) if not _is_stale(folder / name, oldest)}


def _spooled(folder: Path) -> set[str]:
    return {path.name for path in folder.iterdir() if path.suffix == _SUFFIX}


def _is_stale(path: Path, oldest: float) -> bool:
    try:
        return path.stat().st_mtime < oldest
    except OSError:  # gone or in use: taking it will tell
        return False
