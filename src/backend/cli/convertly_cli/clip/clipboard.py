"""The system clipboard on Windows and macOS: read an image, put back an image or a file.

Pillow reads it. Writing starts PowerShell or `osascript`; the path reaches them as data (the
environment or an argument), never as part of a script.
"""

import logging
import os
import subprocess
import sys
from typing import TYPE_CHECKING, Final

from convertly_cli.common import powershell

if TYPE_CHECKING:
    from pathlib import Path

    from PIL.Image import Image

logger = logging.getLogger(__name__)

_TIMEOUT_SECONDS: Final = 30
_READ_FAILED: Final = "cannot read the clipboard"
_WRITE_FAILED: Final = "cannot put the result on the clipboard"
_COPY_IMAGE: Final = "set the clipboard to (read (POSIX file (item 1 of argv)) as «class PNGf»)"
_COPY_FILE: Final = "set the clipboard to (POSIX file (item 1 of argv))"


class ClipboardError(Exception):
    """The clipboard could not be read or written; the message is for people.

    Args:
        message: What went wrong.
        hint: What to do instead, if anything helps.
    """

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.hint = hint


def supported() -> bool:
    """Whether `clip` works on this system."""
    return sys.platform in ("win32", "darwin")


def read_image(folder: Path) -> Path:
    """Save the copied image as `clipboard.png` in `folder`.

    Raises:
        ClipboardError: there is no image, or it cannot be read.
    """
    path = folder / "clipboard.png"
    try:
        found = _grab()
        if found is not None and not isinstance(found, list):
            found.save(path, "PNG", compress_level=1)  # it is converted at once: speed over size
            return path
    except Exception as exc:  # Pillow raises many kinds for a busy clipboard or a broken image
        logger.debug("could not read the clipboard", exc_info=True)
        raise ClipboardError(f"{_READ_FAILED}: {exc}") from exc
    if found is None:
        raise ClipboardError("there is no image on the clipboard", "Copy an image, then try again.")
    raise ClipboardError(
        "the clipboard holds a copied file, not an image",
        "Convert the file itself: convertly FILE -t FORMAT",
    )


def write(path: Path, *, as_image: bool) -> None:
    """Put `path` on the clipboard: the picture in a PNG file (`as_image`), or the file itself.

    Raises:
        ClipboardError: the clipboard could not be changed.
    """
    argv, extra = command_for(path, sys.platform, as_image=as_image)
    try:
        done = _run(argv, {**os.environ, **extra})
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("could not run %s", argv[0], exc_info=True)
        raise ClipboardError(_WRITE_FAILED) from exc
    if done.returncode != 0:
        said = done.stderr.decode(errors="replace").strip()
        logger.debug("%s exited with %s: %s", argv[0], done.returncode, said)
        raise ClipboardError(_WRITE_FAILED)


def command_for(path: Path, platform: str, *, as_image: bool) -> tuple[list[str], dict[str, str]]:
    """The program that copies `path` on `platform`, and the variables to add to its environment."""
    if platform == "win32":
        env = {"CONVERTLY_PATH": str(path), "CONVERTLY_AS_IMAGE": "1" if as_image else ""}
        return powershell.command("convertly_cli.clip", "copy.ps1"), env
    lines = ("on run argv", _COPY_IMAGE if as_image else _COPY_FILE, "end run")
    return ["osascript", *(part for line in lines for part in ("-e", line)), str(path)], {}


def _grab() -> Image | list[str] | None:
    from PIL import ImageGrab

    return ImageGrab.grabclipboard()


def _run(argv: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 - an argument list, no shell; the path is data
        argv,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=_TIMEOUT_SECONDS,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
