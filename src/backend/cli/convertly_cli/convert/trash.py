"""`--replace`: move an original to the system trash once its result is in place.

The original is never deleted. If it cannot go to the trash, every file stays where it is and the
caller reports the item as failed.

On Windows, send2trash asks the shell to recycle without confirmation, and where the shell cannot
recycle (a USB stick, a network share, a file too big for the Recycle Bin, a bin set to delete at
once) it deletes the file for good and reports success. So there a hard link keeps the file while it
is sent: if the link is its last name afterwards, the file was not recycled and is put back.
"""

import sys
from typing import TYPE_CHECKING

from send2trash import send2trash

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

STAGING_SUFFIX = ".convertly-replace"
KEEP_SUFFIX = ".convertly-keep"
CHECK_RECYCLED = sys.platform == "win32"


class NotRenamedError(OSError):
    """The original is in the trash, but the staged result could not take its name."""


def move_to_trash(path: Path) -> None:
    """Move `path` to the system trash, or raise `OSError` and leave it where it is."""
    if CHECK_RECYCLED:
        recycle_checked(path, send2trash)
    else:
        send2trash(path)


def recycle_checked(path: Path, send: Callable[[Path], object]) -> None:
    """`send(path)` to the trash, putting `path` back if it was deleted rather than kept."""
    keep = path.with_name(f".{path.name}{KEEP_SUFFIX}")
    try:
        keep.hardlink_to(path)
    except OSError as exc:
        reason = exc.strerror or str(exc)
        message = f"cannot tell whether the trash on this drive keeps files ({reason})"
        raise OSError(message) from exc
    try:
        send(path)
    except BaseException:
        _drop_keep(path, keep)
        raise
    if path.exists():
        _drop_keep(path, keep)
        raise OSError("the trash left the file where it was")
    if keep.stat().st_nlink > 1:  # the trash holds the other name
        keep.unlink()
        return
    keep.replace(path)
    raise OSError("no trash for it on this drive, so it would have been deleted")


def _drop_keep(path: Path, keep: Path) -> None:
    """Remove the extra name `keep`, or give it back to `path` if that is gone."""
    if path.exists():
        keep.unlink()
    else:
        keep.replace(path)


def staging_path(original: Path) -> Path:
    """Where a same-format result waits while its original goes to the trash: a hidden file."""
    return original.with_name(f".{original.name}{STAGING_SUFFIX}")


def replace_original(src: Path, output: Path) -> Path:
    """Move `src` to the trash; a staged result then takes its name. Returns the result's path.

    Raises:
        NotRenamedError: `src` is in the trash, but the staged result keeps its staging name.
        OSError: `src` could not be moved to the trash; nothing moved.
    """
    move_to_trash(src)
    if output != staging_path(src):
        return output
    try:
        output.replace(src)
    except OSError as exc:
        raise NotRenamedError(exc.errno, exc.strerror or str(exc)) from exc
    return src
