"""Download a pinned program, check it and put it where core looks for it.

Nothing from the archive runs before its SHA-256 matched, and the program
is moved into place last, so a failure leaves the copy that was there before.
"""

import contextlib
import json
import platform
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Final

from convertly_cli.convert.download import fetch
from convertly_cli.install.archive import extract_pandoc, matches
from convertly_cli.install.builds import FFMPEG
from convertly_cli.install.pandoc_builds import PANDOC
from convertly_core.errors import ConvertlyError
from convertly_core.framework.programs import managed_path, tools_dir
from convertly_core.framework.requirements import FFMPEG as VIDEO
from convertly_core.framework.requirements import PANDOC as DOCUMENT
from convertly_core.framework.requirements import clear_cache, current_os

if TYPE_CHECKING:
    from convertly_cli.install.builds import Build
    from convertly_core.framework.progress import ProgressCallback

PROGRAMS: Final = {p.program: p for p in (VIDEO, DOCUMENT)}
_BUILDS: Final = {"ffmpeg": FFMPEG, "pandoc": PANDOC}
_MEMBER: Final = "imageio_ffmpeg/binaries/ffmpeg-"
_MIN_GLIBC: Final = (2, 28)
_MACHINES: Final = {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}
_WINDOWS: Final = {"win-amd64": "x86_64", "win-arm64": "aarch64"}
_NO_WINDOW: Final = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class InstallError(Exception):
    """The program could not be installed or removed; a one-line message for the user."""


def build_for_this_system(name: str) -> Build | None:
    """The build that runs here, or None: 32-bit, musl, an old glibc or another system."""
    match sys.platform:
        case "win32":  # the Python's architecture: x64 Python on ARM runs x64 programs
            system, machine = "windows", _WINDOWS.get(sysconfig.get_platform())
        case "darwin":
            system, machine = "macos", _MACHINES.get(platform.machine().lower())
        case "linux" if name == "pandoc" or _glibc() >= _MIN_GLIBC:
            system, machine = "linux", _MACHINES.get(platform.machine().lower())
        case _:
            return None
    return _BUILDS[name].get(f"{system}-{machine}")


def _glibc() -> tuple[int, ...]:
    """The glibc version; empty, so lower than any, with another C library."""
    name, version = platform.libc_ver()
    if name != "glibc":
        return ()
    return tuple(int(part) for part in version.split(".") if part.isdigit())


def download_size(build: Build) -> str:
    """How much `install` downloads, for people: "39 MB"."""
    return f"{round(build.size / 1_000_000)} MB"


def manual_hint(name: str) -> str:
    """How to install a program on a system without a build of ours."""
    match current_os():
        case "windows":
            package = "--id JohnMacFarlane.Pandoc" if name == "pandoc" else name
            return f"Install it yourself: winget install {package}"
        case "macos":
            return f"Install it yourself: brew install {name}"
        case _:
            return f"Install {name} with your package manager."


def install(build: Build, *, progress: ProgressCallback) -> Path:
    """Download `build`, check it and put its program in place; returns the program's path.

    Raises:
        InstallError: Any step failed. An earlier copy is still there and still works.
    """
    name = build.program
    target = managed_path(name)
    try:
        tools_dir().mkdir(parents=True, exist_ok=True)
        # Next to the destination, so that the last step is a rename.
        with tempfile.TemporaryDirectory(
            prefix=".download-", dir=tools_dir(), ignore_cleanup_errors=True
        ) as folder:
            archive = _download(build, Path(folder), progress)
            program = Path(folder) / target.name
            _extract(archive, program, build)
            check_runs(program)
            _place(program, target)
    except OSError as err:
        raise InstallError(f"cannot install {name}: {err.strerror or err}") from err
    _write_version(name, build.version)
    clear_cache()
    return target


def _download(build: Build, folder: Path, progress: ProgressCallback) -> Path:
    """Fetch the archive into `folder`; its size and SHA-256 must be the pinned ones."""
    try:
        archive = fetch(build.url, folder, limit=build.size, progress=progress)
    except ConvertlyError as err:
        raise InstallError(str(err)) from err
    if not matches(archive, build):
        raise InstallError(
            f"the downloaded {build.program} does not match its checksum; nothing was changed"
        )
    return archive


def _extract(package: Path, program: Path, build: Build) -> None:
    """Copy only the executable, never using archive paths as destinations."""
    try:
        if build.url.endswith(".tar.gz"):
            extract_pandoc(package, program, build)
        else:
            with zipfile.ZipFile(package) as zipped:
                if build.program == "ffmpeg":
                    members = [n for n in zipped.namelist() if n.startswith(_MEMBER)]
                else:
                    members = [n for n in zipped.namelist() if n.split("/")[-1] == program.name]
                if len(members) != 1:
                    raise InstallError(f"the downloaded package holds no {build.program}")
                with zipped.open(members[0]) as binary, program.open("wb") as out:
                    shutil.copyfileobj(binary, out)
    except (tarfile.TarError, zipfile.BadZipFile, KeyError) as err:
        raise InstallError(f"invalid {build.program} archive") from err
    program.chmod(0o755)


def check_runs(program: Path) -> None:
    """Make sure the program starts on this system."""
    try:
        subprocess.run(  # noqa: S603 - the program whose checksum just matched
            [program, *PROGRAMS[program.stem].version_args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
            check=True,
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as err:
        raise InstallError(f"the downloaded {program.stem} does not run on this system") from err


def _place(program: Path, target: Path) -> None:
    target.parent.mkdir(exist_ok=True)
    try:
        program.replace(target)
    except PermissionError as err:  # Windows locks a running program
        raise _in_use(program.stem) from err


def _in_use(name: str) -> InstallError:
    return InstallError(f"{name} is in use; stop running conversions and try again")


def _version_file(name: str) -> Path:
    return managed_path(name).with_suffix(".json")


def _write_version(name: str, version: str) -> None:
    # Only for display and to notice an older copy: the program works without it.
    with contextlib.suppress(OSError):
        _version_file(name).write_text(json.dumps({"version": version}), encoding="utf-8")


def installed_version(name: str) -> str | None:
    """The version of convertly's own copy, or None when there is none or it is unknown."""
    if not managed_path(name).is_file():
        return None
    try:
        version = json.loads(_version_file(name).read_text(encoding="utf-8"))["version"]
    except OSError, ValueError, KeyError, TypeError:
        return None
    return version if isinstance(version, str) else None


def remove(name: str) -> bool:
    """Delete convertly's own copy; False when there was none.

    Raises:
        InstallError: It cannot be deleted, e.g. because it is running.
    """
    program = managed_path(name)
    if not program.exists():
        return False
    try:
        program.unlink()
    except PermissionError as err:
        raise _in_use(program.stem) from err
    except OSError as err:
        raise InstallError(f"cannot remove {name}: {err.strerror or err}") from err
    with contextlib.suppress(OSError):  # leftovers do no harm
        _version_file(name).unlink(missing_ok=True)
        program.parent.rmdir()
    clear_cache()
    return True
