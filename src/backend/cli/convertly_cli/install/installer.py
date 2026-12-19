"""Download a pinned ffmpeg, check it and put it where core looks for it.

The wheel is only read as a zip. Nothing from it runs before its SHA-256 matched, and the program
is moved into place last, so a failure leaves the copy that was there before.
"""

import contextlib
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import urllib.request
import zipfile
from http.client import HTTPException, HTTPResponse
from pathlib import Path
from typing import TYPE_CHECKING, Final
from urllib.error import HTTPError, URLError

from convertly_cli.install.builds import FFMPEG
from convertly_core import __version__
from convertly_core.framework.programs import managed_path, tools_dir
from convertly_core.framework.progress import Progress
from convertly_core.framework.requirements import clear_cache, current_os

if TYPE_CHECKING:
    from convertly_cli.install.builds import Build
    from convertly_core.framework.progress import ProgressCallback

PROGRAM: Final = "ffmpeg"
_MEMBER: Final = "imageio_ffmpeg/binaries/ffmpeg-"
_TIMEOUT_SECONDS: Final = 30.0
_CHUNK: Final = 256 * 1024
_MIN_GLIBC: Final = (2, 28)
_MACHINES: Final = {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}
_WINDOWS: Final = {"win-amd64": "x86_64", "win-arm64": "aarch64"}
_NO_WINDOW: Final = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class InstallError(Exception):
    """The program could not be installed or removed; a one-line message for the user."""


def build_for_this_system() -> Build | None:
    """The build that runs here, or None: 32-bit, musl, an old glibc or another system."""
    match sys.platform:
        case "win32":  # the Python's architecture: x64 Python on ARM runs x64 programs
            system, machine = "windows", _WINDOWS.get(sysconfig.get_platform())
        case "darwin":
            system, machine = "macos", _MACHINES.get(platform.machine().lower())
        case "linux" if _glibc() >= _MIN_GLIBC:
            system, machine = "linux", _MACHINES.get(platform.machine().lower())
        case _:
            return None
    return FFMPEG.get(f"{system}-{machine}")


def _glibc() -> tuple[int, ...]:
    """The glibc version; empty, so lower than any, with another C library."""
    name, version = platform.libc_ver()
    if name != "glibc":
        return ()
    return tuple(int(part) for part in version.split(".") if part.isdigit())


def manual_hint() -> str:
    """How to install ffmpeg on a system without a build of ours."""
    match current_os():
        case "windows":
            return "Install it yourself: winget install ffmpeg"
        case "macos":
            return "Install it yourself: brew install ffmpeg"
        case _:
            return "Install ffmpeg with your package manager."


def install(build: Build, *, progress: ProgressCallback) -> Path:
    """Download `build`, check it and put its ffmpeg in place; returns the program's path.

    Raises:
        InstallError: Any step failed. An earlier copy is still there and still works.
    """
    target = managed_path(PROGRAM)
    try:
        tools_dir().mkdir(parents=True, exist_ok=True)
        # Next to the destination, so that the last step is a rename.
        with tempfile.TemporaryDirectory(
            prefix=".download-", dir=tools_dir(), ignore_cleanup_errors=True
        ) as folder:
            wheel = Path(folder) / "wheel.zip"
            _download(build, wheel, progress)
            program = Path(folder) / target.name
            _extract(wheel, program)
            check_runs(program)
            _place(program, target)
    except OSError as err:
        raise InstallError(f"cannot install ffmpeg: {err.strerror or err}") from err
    _write_version(build.version)
    clear_cache()
    return target


def _open(url: str) -> HTTPResponse:
    request = urllib.request.Request(  # noqa: S310 - the table's own https links
        url, headers={"User-Agent": f"convertly/{__version__}"}
    )
    response = urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS)  # noqa: S310
    assert isinstance(response, HTTPResponse)  # noqa: S101 - what every http(s) link gives
    return response


def _download(build: Build, wheel: Path, progress: ProgressCallback) -> None:
    """Fetch the wheel into `wheel`; its size and SHA-256 must be the pinned ones."""
    digest = hashlib.sha256()
    size = 0
    progress(Progress(0.0, "download"))
    try:
        with _open(build.url) as response, wheel.open("wb") as out:
            while size <= build.size and (chunk := response.read(_CHUNK)):
                out.write(chunk)
                digest.update(chunk)
                size += len(chunk)
                progress(Progress(min(size / build.size, 1.0), "download"))
    except HTTPError as err:
        raise InstallError(f"cannot download ffmpeg: the server answered {err.code}") from err
    except URLError as err:
        raise InstallError(f"cannot download ffmpeg: {err.reason}") from err
    except (HTTPException, TimeoutError) as err:
        raise InstallError("cannot download ffmpeg: the connection broke off") from err
    if size != build.size or digest.hexdigest() != build.sha256:
        raise InstallError("the downloaded ffmpeg does not match its checksum; nothing was changed")


def _extract(wheel: Path, program: Path) -> None:
    """Copy only the ffmpeg program out of `wheel`."""
    with zipfile.ZipFile(wheel) as archive:
        members = [n for n in archive.namelist() if n.startswith(_MEMBER)]
        if len(members) != 1:
            raise InstallError("the downloaded package holds no ffmpeg")
        with archive.open(members[0]) as source, program.open("wb") as out:
            shutil.copyfileobj(source, out)
    program.chmod(0o755)


def check_runs(program: Path) -> None:
    """Make sure the program starts on this system."""
    try:
        subprocess.run(  # noqa: S603 - the program whose checksum just matched
            [program, "-version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
            check=True,
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as err:
        raise InstallError("the downloaded ffmpeg does not run on this system") from err


def _place(program: Path, target: Path) -> None:
    target.parent.mkdir(exist_ok=True)
    try:
        program.replace(target)
    except PermissionError as err:  # Windows locks a running program
        raise _in_use() from err


def _in_use() -> InstallError:
    return InstallError("ffmpeg is in use; stop running conversions and try again")


def _version_file() -> Path:
    return managed_path(PROGRAM).with_name("ffmpeg.json")


def _write_version(version: str) -> None:
    # Only for display and to notice an older copy: the program works without it.
    with contextlib.suppress(OSError):
        _version_file().write_text(json.dumps({"version": version}), encoding="utf-8")


def installed_version() -> str | None:
    """The version of convertly's own copy, or None when there is none or it is unknown."""
    if not managed_path(PROGRAM).is_file():
        return None
    try:
        version = json.loads(_version_file().read_text(encoding="utf-8"))["version"]
    except OSError, ValueError, KeyError, TypeError:
        return None
    return version if isinstance(version, str) else None


def remove() -> bool:
    """Delete convertly's own copy; False when there was none.

    Raises:
        InstallError: It cannot be deleted, e.g. because it is running.
    """
    program = managed_path(PROGRAM)
    if not program.exists():
        return False
    try:
        program.unlink()
    except PermissionError as err:
        raise _in_use() from err
    except OSError as err:
        raise InstallError(f"cannot remove ffmpeg: {err.strerror or err}") from err
    with contextlib.suppress(OSError):  # leftovers do no harm
        _version_file().unlink(missing_ok=True)
        program.parent.rmdir()
    clear_cache()
    return True
