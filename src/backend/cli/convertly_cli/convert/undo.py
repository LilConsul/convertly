"""`--undoable`: put a run's new files in place by a copy of the Windows shell, so Ctrl+Z removes them.

Explorer's undo covers only what the shell did. So, once converted, the new files of each output
folder move by rename into a hidden staging folder in that same folder, and one shell copy with
"allow undo" puts them back: one copy per folder is one Ctrl+Z per folder.

An output is never lost or replaced. The shell copy never says yes to all, and its script refuses
to start when a name is taken. Every staged file that did not arrive is moved back by rename; when
its name is taken meanwhile, it is kept under a free name next to it, which the end notice reports.
A staging folder holds an owner lock while its run lives, so one a killed run left behind is put
back by the next run in that folder. Only the files given are moved. Standard library only.
"""

import contextlib
import filecmp
import logging
import math
import os
import secrets
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from convertly_cli.integrate import gather

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

logger = logging.getLogger(__name__)

NO_UI = 4  # FOF_SILENT: no progress window
ALLOW_UNDO = 64  # FOF_ALLOWUNDO: Explorer's Ctrl+Z can remove the copies
NO_ERROR_UI = 1024  # FOF_NOERRORUI
UNDO_FLAGS = NO_UI | ALLOW_UNDO | NO_ERROR_UI  # never FOF_NOCONFIRMATION: it would replace files
STAGING_PREFIX = ".convertly-undo-"
OWNER = "owner"  # locked by the run that staged; free once that run is gone
FILES = "files"  # what the shell copies

type Copier = Callable[[Path, Path], bool]
"""Copies every file of a staging folder into a folder; True once all have arrived."""

_FILE_ATTRIBUTE_HIDDEN = 0x2
_WAIT_SECONDS = 30  # for the copy to finish, plus a second per 10 MB
_BYTES_PER_SECOND = 10_000_000
_NETWORK_WAIT_SECONDS = 60  # a network folder: more to start with, and a second per 2 MB
_NETWORK_BYTES_PER_SECOND = 2_000_000
_GRACE_SECONDS = 15  # for PowerShell itself, beyond the wait its script keeps to
_CLOCK_SLACK = 2.0  # seconds a file system's clock may be behind ours
_FREE_NAMES = 1000
_NAME_TRIES = 10
_CHUNK = 1 << 20
_COPY_SCRIPT = """\
$ErrorActionPreference = 'Stop'
$staging = $env:CONVERTLY_STAGING
$folder = $env:CONVERTLY_FOLDER
$shell = New-Object -ComObject Shell.Application
$from = $shell.Namespace($staging)
$to = $shell.Namespace($folder)
if ($null -eq $from -or $null -eq $to) { exit 2 }
$files = @(Get-ChildItem -LiteralPath $staging -File -Force)
foreach ($file in $files) {
    # A name taken meanwhile: never let the shell replace it, nor ask about it.
    if (Test-Path -LiteralPath ([IO.Path]::Combine($folder, $file.Name))) { exit 3 }
}
$to.CopyHere($from.Items(), [int]$env:CONVERTLY_FLAGS)
$deadline = [DateTime]::UtcNow.AddSeconds([int]$env:CONVERTLY_WAIT)
$busy = @{}
function Test-Arrived($file) {
    $path = [IO.Path]::Combine($folder, $file.Name)
    if (-not [IO.File]::Exists($path)) { return $false }
    try {
        # Shared, so a sync client, virus scanner or the indexer reading it does not hold us up.
        $stream = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite')
        # The copy dates the file only once it is done; a full length alone may be preallocated.
        try {
            return $stream.Length -eq $file.Length -and [IO.File]::GetLastWriteTimeUtc($path) -eq $file.LastWriteTimeUtc
        } finally { $stream.Dispose() }
    } catch [IO.IOException] {
        # The copy still writes it, or another program locked it: whole and dated, it is busy only briefly.
        $info = [IO.FileInfo]::new($path)
        if ($info.Length -ne $file.Length -or $info.LastWriteTimeUtc -ne $file.LastWriteTimeUtc) { return $false }
        if (-not $busy.ContainsKey($file.Name)) { $busy[$file.Name] = [DateTime]::UtcNow }
        return ([DateTime]::UtcNow - $busy[$file.Name]).TotalSeconds -gt 2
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
            wait = copy_seconds(staging, folder)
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
        recover(folder)
        where.update(_place_in(folder, files, copier))
    return where


def kept_aside(where: dict[Path, Path]) -> list[tuple[Path, Path]]:
    """The outputs that are not at their own name: (the name it should have, where it is)."""
    return [(wanted, actual) for wanted, actual in where.items() if wanted != actual]


def recover(folder: Path) -> None:
    """Put back the files of every staging folder in `folder` whose run is gone."""
    try:
        roots = [path for path in folder.glob(f"{STAGING_PREFIX}*") if path.is_dir()]
    except OSError:
        return
    for root in roots:
        _recover(root, folder)


def copy_seconds(staging: Path, folder: Path) -> int:
    """How long the copy of `staging` into `folder` may take, in whole seconds."""
    size = sum(path.stat().st_size for path in staging.iterdir())
    if str(folder).startswith(("\\\\", "//")):  # a network share
        return _NETWORK_WAIT_SECONDS + math.ceil(size / _NETWORK_BYTES_PER_SECOND)
    return _WAIT_SECONDS + math.ceil(size / _BYTES_PER_SECOND)


@dataclass(frozen=True, slots=True)
class _Staging:
    root: Path
    owner: int  # the open, locked owner file
    since: float  # when staging began

    @property
    def files(self) -> Path:
        return self.root / FILES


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
                file.rename(staging.files / file.name)
            except OSError:
                logger.debug("cannot stage %s; it stays where it is", file, exc_info=True)
                continue
            staged.append(file)
        if staged:
            _copy(copier, staging.files, folder)
    finally:
        # Even after Ctrl+C: a staged file is never left in the hidden folder.
        where = {file: _restore(staging.files / file.name, file, staging.since) for file in staged}
        gather.let_go(staging.owner)
        _remove(staging.root)
    return where


def _make_staging(folder: Path) -> _Staging:
    since = time.time()
    root = _new_root(folder)
    try:
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.kernel32.SetFileAttributesW(str(root), _FILE_ATTRIBUTE_HIDDEN)
        owner = gather.try_hold(root / OWNER)
        if owner is None:
            raise OSError(f"{root} is in use")  # noqa: TRY301 - cleaned up below like any failure
    except OSError:
        _remove(root)
        raise
    try:
        (root / FILES).mkdir()
    except OSError:
        gather.let_go(owner)
        _remove(root)
        raise
    return _Staging(root, owner, since)


def _new_root(folder: Path) -> Path:
    """A new staging folder with a short random name; another draw when one is taken."""
    for _ in range(_NAME_TRIES - 1):
        root = folder / f"{STAGING_PREFIX}{secrets.token_hex(4)}"
        try:
            root.mkdir()
        except FileExistsError:
            continue
        return root
    root = folder / f"{STAGING_PREFIX}{secrets.token_hex(4)}"
    root.mkdir()
    return root


def _recover(root: Path, folder: Path) -> None:
    """Put back the files of staging folder `root` if its run is gone; leave it if it lives."""
    owner = root / OWNER
    try:
        fd = gather.try_hold(owner)
    except OSError:
        return
    if fd is None:
        return  # its run is still going
    try:
        since = owner.stat().st_mtime
        files = root / FILES
        for staged in list(files.iterdir()) if files.is_dir() else []:
            where = _restore(staged, folder / staged.name, since)
            logger.warning("put back %s, which a stopped run had left in %s", where, root)
    except OSError:
        logger.warning("cannot put back what a stopped run left in %s", root, exc_info=True)
    finally:
        gather.let_go(fd)
    _remove(root)


def _copy(copier: Copier, staging: Path, folder: Path) -> None:
    try:
        if not copier(staging, folder):
            logger.warning("the results in %s are put back without undo", folder)
    except Exception:  # whatever happened, the files are put back after this
        logger.warning("the shell copy failed; the results are put back", exc_info=True)


def _restore(staged: Path, wanted: Path, since: float) -> Path:
    """Where the file staged for `wanted` ends: its copy arrived, or it is moved back."""
    if _arrived(staged, wanted):
        try:
            staged.unlink()
        except OSError:
            logger.warning("cannot remove the staged copy %s", staged, exc_info=True)
        return wanted
    if _is_partial_copy(staged, wanted, since):
        with contextlib.suppress(OSError):
            wanted.unlink()  # our own copy, stopped halfway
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
    """Whether `wanted` holds the staged file whole, byte for byte."""
    try:
        return wanted.is_file() and filecmp.cmp(staged, wanted, shallow=False)
    except OSError:
        return False


def _is_partial_copy(staged: Path, wanted: Path, since: float) -> bool:
    """Whether `wanted` is our own copy stopped halfway, made since staging began.

    The copy may have made the file full size first, so it is the start of the staged file,
    then nothing or zeros.
    """
    try:
        info = wanted.stat()
        if not wanted.is_file() or info.st_size > staged.stat().st_size:
            return False
        made = info.st_birthtime if sys.platform in {"win32", "darwin"} else info.st_mtime
        return made >= since - _CLOCK_SLACK and _is_prefix(wanted, staged)
    except OSError:
        return False


def _is_prefix(part: Path, whole: Path) -> bool:
    """Whether `part` holds the bytes of `whole` up to some point, and only zeros after it."""
    copied = True
    with part.open("rb") as start, whole.open("rb") as full:
        while chunk := start.read(_CHUNK):
            if copied:
                same = _common_length(chunk, full.read(len(chunk)))
                copied, chunk = same == len(chunk), chunk[same:]
            if chunk.count(0) != len(chunk):
                return False
    return True


def _common_length(first: bytes, second: bytes) -> int:
    """How many leading bytes `first` and `second` share."""
    for i, (a, b) in enumerate(zip(first, second, strict=False)):
        if a != b:
            return i
    return min(len(first), len(second))


def _free_names(wanted: Path) -> Iterator[Path]:
    yield wanted
    for n in range(1, _FREE_NAMES):
        yield wanted.with_name(f"{wanted.stem} ({n}){wanted.suffix}")


def _remove(root: Path) -> None:
    """Remove a staging folder that holds nothing of the user's any more."""
    with contextlib.suppress(OSError):
        (root / OWNER).unlink(missing_ok=True)
    for folder in (root / FILES, root):
        with contextlib.suppress(OSError):
            folder.rmdir()
    if root.exists():
        logger.warning("cannot remove the staging folder %s", root)
