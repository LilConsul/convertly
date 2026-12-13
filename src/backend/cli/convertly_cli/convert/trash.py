"""`--replace`: move an original to the system trash once its result is in place.

The original is never deleted. If it cannot go to the trash, every file stays where it is and the
caller reports the item as failed.
"""

from typing import TYPE_CHECKING

from send2trash import send2trash

if TYPE_CHECKING:
    from pathlib import Path

STAGING_SUFFIX = ".convertly-replace"


def move_to_trash(path: Path) -> None:
    """Move `path` to the system trash. send2trash raises `OSError` (or a subclass) on failure."""
    send2trash(path)


def staging_path(original: Path) -> Path:
    """Where a same-format result waits while its original goes to the trash: a hidden file."""
    return original.with_name(f".{original.name}{STAGING_SUFFIX}")


def replace_original(src: Path, output: Path) -> Path:
    """Move `src` to the trash; a staged result then takes its name. Returns the result's path.

    Raises:
        OSError: `src` could not be moved to the trash (nothing moved) or the staged result
            could not be renamed (the original is in the trash, the result keeps its name).
    """
    move_to_trash(src)
    if output != staging_path(src):
        return output
    output.replace(src)
    return src
