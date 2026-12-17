"""`--undoable`: put a run's new files in place by a copy of the Windows shell, so Ctrl+Z removes them.

Explorer's undo covers only what the shell did. So, once converted, the new files of each output
folder move by rename into a hidden staging folder in that same folder, and one shell copy with
"allow undo" puts them back: one copy per folder is one Ctrl+Z per folder.

An output is never lost. Every staged file that did not arrive is moved back by rename; when its
name is taken meanwhile, it is kept under a free name next to it, which the end notice reports.
Only the files given are moved. Standard library only.
"""

import contextlib
import filecmp
import logging
import math
import os
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

logger = logging.getLogger(__name__)

NO_UI = 4  # FOF_SILENT: no progress window
YES_TO_ALL = 16  # FOF_NOCONFIRMATION
ALLOW_UNDO = 64  # FOF_ALLOWUNDO: Explorer's Ctrl+Z can remove the copies
NO_ERROR_UI = 1024  # FOF_NOERRORUI
UNDO_FLAGS = NO_UI | YES_TO_ALL | ALLOW_UNDO | NO_ERROR_UI
STAGING_PREFIX = ".convertly-undo-"

type Copier = Callable[[Path, Path], bool]
"""Copies every file of a staging folder into a folder; True once all have arrived."""

_FILE_ATTRIBUTE_HIDDEN = 0x2
_WAIT_SECONDS = 30  # for the copy to finish, plus a second per 10 MB
_BYTES_PER_SECOND = 10_000_000
_GRACE_SECONDS = 15  # for PowerShell itself, beyond the wait its script keeps to
_FREE_NAMES = 1000
_COPY_SCRIPT = """\
$ErrorActionPreference = 'Stop'
$staging = $env:CONVERTLY_STAGING
$folder = $env:CONVERTLY_FOLDER
$shell = New-Object -ComObject Shell.Application
$from = $shell.Namespace($staging)
$to = $shell.Namespace($folder)
if ($null -eq $from -or $null -eq $to) { exit 2 }
$files = @(Get-ChildItem -LiteralPath $staging -File -Force)
$to.CopyHere($from.Items(), [int]$env:CONVERTLY_FLAGS)
$deadline = [DateTime]::UtcNow.AddSeconds([int]$env:CONVERTLY_WAIT)
function Test-Arrived($file) {
    $path = [IO.Path]::Combine($folder, $file.Name)
    if (-not [IO.File]::Exists($path)) { return $false }
    try {
        # The copy holds the file open until it is complete, and may set its size first.
        $stream = [IO.File]::Open($path, 'Open', 'Read', 'None')
        try { return $stream.Length -eq $file.Length } finally { $stream.Dispose() }
    } catch { return $false }
}
while (@($files | Where-Object { -not (Test-Arrived $_) }).Count -gt 0) {
    if ([DateTime]::UtcNow -gt $deadline) { exit 1 }
    Start-Sleep -Milliseconds 100
}
exit 0
"""


@dataclass(frozen=True, slots=True)
class ShellCopy:
    """A `Copier` that runs the Windows shell's copy in a hidden PowerShell and waits for it.

    The shell copies in the background, so the script waits (bounded) until every file has
    arrived whole before it exits; the copy would stop with the process.
    """

    flags: int

    def command(
        self, staging: Path, folder: Path, *, wait: int
    ) -> tuple[list[str], dict[str, str]]:
        """The program to start, and the variables to add to its environment: paths are data."""
        root = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
        powershell = root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        argv = [str(powershell), "-NoProfile", "-NonInteractive", "-Command", _COPY_SCRIPT]
        env = {
            "CONVERTLY_STAGING": str(staging),
            "CONVERTLY_FOLDER": str(folder),
            "CONVERTLY_FLAGS": str(self.flags),
            "CONVERTLY_WAIT": str(wait),
        }
        return argv, env

    def __call__(self, staging: Path, folder: Path) -> bool:
        """Copy the files of `staging` into `folder`; True once every one has arrived."""
        try:
            wait = _wait_for(staging)
            argv, extra = self.command(staging, folder, wait=wait)
            done = subprocess.run(  # noqa: S603 - an argument list, no shell; paths are data
                argv,
                env={**os.environ, **extra},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=wait + _GRACE_SECONDS,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except OSError, ValueError, subprocess.TimeoutExpired:
            logger.warning("the shell could not copy the results into place", exc_info=True)
            return False
        if done.returncode != 0:
            logger.warning("the shell copy did not finish (exit status %s)", done.returncode)
            return False
        return True


def system_copier() -> Copier | None:
    """The shell copy with undo on Windows; None elsewhere, where nothing is placed."""
    return ShellCopy(UNDO_FLAGS) if sys.platform == "win32" else None


def place_undoable(outputs: Sequence[Path]) -> dict[Path, Path]:
    """Put `outputs` in place so that Explorer can undo them; where each one is now."""
    copier = system_copier()
    if copier is None:
        return {output: output for output in outputs}
    return place(outputs, copier)


def place(outputs: Sequence[Path], copier: Copier) -> dict[Path, Path]:
    """Move `outputs` into staging and back with one `copier` call per folder.

    Returns where each output is now: its own path, or a free name next to it when that was
    taken meanwhile. A file that is gone, or that cannot be staged, stays as it is.
    """
    where = {output: output for output in outputs}
    by_folder: dict[Path, list[Path]] = {}
    for output in outputs:
        by_folder.setdefault(output.parent, []).append(output)
    for folder, files in by_folder.items():
        where.update(_place_in(folder, files, copier))
    return where


def kept_aside(where: dict[Path, Path]) -> list[tuple[Path, Path]]:
    """The outputs that are not at their own name: (the name it should have, where it is)."""
    return [(wanted, actual) for wanted, actual in where.items() if wanted != actual]


def _place_in(folder: Path, files: Sequence[Path], copier: Copier) -> dict[Path, Path]:
    try:
        staging = _make_staging(folder)
    except OSError:
        logger.debug("cannot stage the results in %s; Ctrl+Z will not undo them", folder)
        return {}
    staged: list[Path] = []
    where: dict[Path, Path] = {}
    try:
        for file in files:
            try:
                file.rename(staging / file.name)
            except OSError:
                logger.debug("cannot stage %s; it stays where it is", file, exc_info=True)
                continue
            staged.append(file)
        if staged:
            _copy(copier, staging, folder)
    finally:
        # Even after Ctrl+C: a staged file is never left in the hidden folder.
        where = {file: _restore(staging / file.name, file) for file in staged}
        _remove(staging)
    return where


def _make_staging(folder: Path) -> Path:
    staging = folder / f"{STAGING_PREFIX}{uuid.uuid4().hex}"
    staging.mkdir()
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetFileAttributesW(str(staging), _FILE_ATTRIBUTE_HIDDEN)
    return staging


def _copy(copier: Copier, staging: Path, folder: Path) -> None:
    try:
        if not copier(staging, folder):
            logger.warning("the results in %s are put back without undo", folder)
    except Exception:  # whatever happened, the files are put back after this
        logger.warning("the shell copy failed; the results are put back", exc_info=True)


def _restore(staged: Path, wanted: Path) -> Path:
    """Where the file staged for `wanted` ends: its copy arrived, or it is moved back."""
    if _arrived(staged, wanted):
        try:
            staged.unlink()
        except OSError:
            logger.warning("cannot remove the staged copy %s", staged, exc_info=True)
        return wanted
    for candidate in _free_names(wanted):
        if candidate.exists() or candidate.is_symlink():
            continue  # someone else's: never replaced
        try:
            staged.rename(candidate)  # on Windows a rename never replaces a file
        except FileExistsError:
            continue
        except OSError:
            break
        return candidate
    logger.warning("cannot move %s back; it stays at %s", wanted.name, staged)
    return staged


def _arrived(staged: Path, wanted: Path) -> bool:
    """Whether `wanted` holds the staged file whole: same size and time, else the same bytes."""
    try:
        return wanted.is_file() and filecmp.cmp(staged, wanted, shallow=True)
    except OSError:
        return False


def _free_names(wanted: Path) -> Iterator[Path]:
    yield wanted
    for n in range(1, _FREE_NAMES):
        yield wanted.with_name(f"{wanted.stem} ({n}){wanted.suffix}")


def _remove(staging: Path) -> None:
    with contextlib.suppress(OSError):
        staging.rmdir()
    if staging.exists():
        logger.warning("cannot remove the staging folder %s", staging)


def _wait_for(staging: Path) -> int:
    """How long the copy of `staging` may take, in whole seconds."""
    size = sum(path.stat().st_size for path in staging.iterdir())
    return _WAIT_SECONDS + math.ceil(size / _BYTES_PER_SECOND)
