"""`convertlyw`: what a click in the right-click menu runs, with no window.

`convertlyw TARGET FILE` converts, `convertlyw --pick FILE` ("Other...") opens a console that asks
for the format. Explorer starts one process per selected file; one of them gets them all (`gather`).
On macOS, Finder's Quick Action passes every selected file at once: `convertlyw --choose FILE...`
asks for the format in a list, then converts them all.

Nobody sees a traceback here, so every way to end tells the user with one notification. `convert`
sends it itself once its command line has parsed; `main` sends it for everything else. Imports at
the top stay light: they run in every process of a click.
"""

import contextlib
import io
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from convertly_cli.integrate import gather

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_cli.integrate.menu import Entry

PICK = "--pick"
CHOOSE = "--choose"
LOG_LIMIT = 1_000_000  # bytes after which the log starts again

PLACE_LOCK = "place.lock"  # in the clicks folder; held while a click converts and places
PLACE_WAIT = 600.0  # seconds a click waits for the one before it at most

_PICK_SPOOL = "pick-format"  # the hyphen keeps it apart from every format name
# A Quick Action starts with a bare PATH; these hold the tools a terminal finds (ffmpeg, ...).
HOMEBREW_PATHS = ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin")
_LIST_SCRIPT = (
    "on run argv",
    "activate",
    (
        'set picked to choose from list (items 2 thru -1 of argv) with title "Convertly" '
        'with prompt (item 1 of argv) OK button name "Convert"'
    ),
    'if picked is false then return ""',
    "return item 1 of picked",
    "end run",
)


class _RefusedError(Exception):
    """A click that cannot run, with a message for the user."""


def main(argv: list[str] | None = None) -> None:
    """Entry point: `TARGET FILE`, `--pick FILE` or `--choose FILE...`."""
    files: list[str] = []
    try:
        _replace_missing_streams()
        match sys.argv[1:] if argv is None else argv:
            case [str() as flag, *chosen] if flag == CHOOSE and chosen:
                files = [str(Path(file).absolute()) for file in chosen]
                os.chdir(Path.home())
                _choose(files)
                return
            case [target, file]:
                # Before the working directory changes; it also keeps a leading `-` off the name.
                files = [str(Path(file).absolute())]
            case _:
                raise _RefusedError(  # noqa: TRY301 - every ending is reported below
                    'right-click a file and choose "Convert with Convertly" instead'
                )
        files = gather.gather(_spool_name(target), files[0])
        if not files:
            return  # another process of this click has them
        # Settings are read from the working directory, and the clicked folder must not set any.
        # Only now, so that a home folder that cannot be reached is one notice and not one per file.
        os.chdir(Path.home())
        if target == PICK:
            _open_console(files)
        else:
            _convert(files, target)
    except Exception as error:  # noqa: BLE001 - logged and shown: nobody else would hear of it
        _report(error, files)


def _replace_missing_streams() -> None:
    """Stand-ins for the standard streams, which are None in a program without a console."""
    if sys.stdin is None:
        sys.stdin = io.StringIO()  # unlike the null device on Windows, it is no terminal
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            # Any file name can be printed, whatever the system's code page.
            stream = Path(os.devnull).open("w", encoding="utf-8", errors="backslashreplace")  # noqa: SIM115
            setattr(sys, name, stream)


def _spool_name(target: str) -> str:
    """The folder name under which the files of this menu entry are gathered."""
    if target == PICK:
        return _PICK_SPOOL
    if not (target.isascii() and target.isalnum()):
        raise _RefusedError(f"'{target}' is not a format name")
    return target


def _extend_path() -> None:
    """On macOS, add the Homebrew and MacPorts folders that exist and are not on PATH yet."""
    if sys.platform != "darwin":
        return
    parts = [part for part in os.environ.get("PATH", "").split(os.pathsep) if part]
    parts += [f for f in HOMEBREW_PATHS if f not in parts and Path(f).is_dir()]
    os.environ["PATH"] = os.pathsep.join(parts)


def _choose(files: list[str]) -> None:
    """Find the formats every file can become, ask for one, then convert them all."""
    _extend_path()
    from convertly_cli.integrate.menu import common_entries
    from convertly_core.errors import InvalidInputError
    from convertly_core.formats.detection import detect_format
    from convertly_core.framework.catalog import catalog

    sources: list[str] = []
    for file in files:
        try:
            sources.append(detect_format(Path(file)))
        except InvalidInputError as error:  # empty, or no format convertly knows
            raise _RefusedError(str(error)) from None
        except OSError as error:
            raise _RefusedError(f"cannot read {Path(file).name}: {error.strerror}") from None
    rows = catalog().formats
    for source, file in zip(sources, files, strict=True):
        if not common_entries([source], rows):
            raise _RefusedError(f"convertly cannot convert {Path(file).name}")
    entries = common_entries(sources, rows)
    if not entries:
        raise _RefusedError("these files have no format in common")
    target = _ask_format(files, entries)
    if target is not None:
        _convert(files, target, undoable=False)


def _ask_format(files: Sequence[str], entries: Sequence[Entry]) -> str | None:
    """The target picked in a list; None if the list was cancelled.

    The prompt and the labels reach `osascript` as arguments, never inside its script.
    """
    import subprocess

    prompt = (
        f"Convert {Path(files[0]).name} to:"
        if len(files) == 1
        else f"Convert {len(files)} files to:"
    )
    labels = [entry.label for entry in entries]
    shown = {
        (label if labels.count(label) == 1 else f"{label} ({entry.target})"): entry.target
        for label, entry in zip(labels, entries, strict=True)
    }
    script = [part for line in _LIST_SCRIPT for part in ("-e", line)]
    try:
        done = subprocess.run(  # noqa: S603 - an argument list, no shell; the text is data
            ["osascript", *script, prompt, *shown],  # noqa: S607 - osascript is in /usr/bin
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as error:
        raise _RefusedError(f"could not show the list of formats: {error}") from error
    if done.returncode != 0:
        lines = done.stderr.strip().splitlines()
        reason = lines[-1] if lines else f"osascript exited with status {done.returncode}"
        raise _RefusedError(f"could not show the list of formats: {reason}")
    picked = done.stdout.strip()
    if not picked:
        return None
    if picked not in shown:
        raise _RefusedError(f"the list returned an unknown format: {picked}")
    return shown[picked]


def _convert(files: Sequence[str], target: str, *, undoable: bool = True) -> None:
    """Run `convert` on `files`; it notifies of every ending it knows of, then exits."""
    import logging

    from convertly_cli.common.notify import NO_WINDOW_VAR
    from convertly_cli.completion.cache import cache_dir

    logger = logging.getLogger(__name__)

    os.environ[NO_WINDOW_VAR] = "1"
    from convertly_cli import app

    args = ["convert", "-t", target, "--notify", "--literal", "--quiet"]
    if undoable:
        args.append("--undoable")
    if (log := _open_log()) is not None:
        args.append(f"--log-file={log}")
    try:
        # One click at a time: a later click checks for existing outputs only once the earlier
        # one has placed its files, so the shell's copy never meets a name taken meanwhile.
        with contextlib.ExitStack() as stack:
            lock = gather.held(cache_dir() / "clicks" / PLACE_LOCK, limit=PLACE_WAIT)
            try:
                held = stack.enter_context(lock)
            except OSError:  # the placing still never replaces a file; it only waits less
                held = False
            if not held:
                logger.warning("could not take %s; converting anyway", PLACE_LOCK)
            with contextlib.suppress(SystemExit):
                app.cli.main([*args, "--", *files], prog_name="convertly", standalone_mode=False)
    finally:
        app.after_run()


def _open_console(files: Sequence[str]) -> None:
    """Start `console` in a window of its own, with the list of files in a temporary file.

    A hundred long paths do not fit on a command line.
    """
    import json
    import subprocess
    import tempfile

    fd, name = tempfile.mkstemp(prefix="convertly-", suffix=".json")
    listed = Path(name)
    # sys.executable is pythonw.exe here, which has no console even when given one.
    python = Path(sys.executable)
    if sys.platform == "win32":
        python = python.with_name("python.exe")
    # -P: the working directory is the home folder, whose files must not be imported.
    argv = [str(python), "-P", "-m", "convertly_cli.integrate.console", str(listed)]
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(files, file)
        subprocess.Popen(  # noqa: S603 - an argument list, no shell
            argv,
            creationflags=subprocess.CREATE_NEW_CONSOLE if sys.platform == "win32" else 0,
        )
    except OSError as error:
        listed.unlink(missing_ok=True)
        raise _RefusedError(f"could not open a window to pick the format: {error}") from error


def _open_log() -> Path | None:
    """The log, ready to append to and emptied once it is too long; None if it cannot be used."""
    from convertly_cli.integrate.installed import log_path

    log = log_path()
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("ab") as file:
            if file.tell() > LOG_LIMIT:
                file.truncate(0)
    except OSError:
        return None
    return log


def _report(error: Exception, files: Sequence[str]) -> None:
    """Log `error` and show it as the one notice of this run."""
    from convertly_cli.common import notify

    os.environ[notify.NO_WINDOW_VAR] = "1"
    with contextlib.suppress(Exception):  # the notice matters more than the log
        _log(error)
    match files:
        case []:
            title = "Convertly cannot run"
        case [file]:
            title = f"Could not convert {Path(file).name}"
        case _:
            title = f"Could not convert {len(files)} files"
    notify.show(notify.Notice(title, _reason(error), error=True))


def _reason(error: Exception) -> str:
    """What to tell the user about `error`; needs only the standard library and core's hint."""
    if isinstance(error, _RefusedError):
        return str(error)
    if isinstance(error, ModuleNotFoundError):
        package = (error.name or "").partition(".")[0]
        if package and not package.startswith("convertly_"):  # ours: a bug, not a bad install
            from convertly_core.install_hint import reinstall_command

            return (
                f"the Python package '{package}' is missing. "
                f"Reinstall convertly: {reinstall_command()}"
            )
    return f"unexpected error: {error or type(error).__name__}"


def _log(error: Exception) -> None:
    """Append `error` with its traceback: `convert` may not have set up logging yet."""
    import time
    import traceback

    if (log := _open_log()) is None:
        return
    with log.open("a", encoding="utf-8", errors="backslashreplace") as file:
        file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} ERROR {__name__}: the click failed\n")
        traceback.print_exception(error, file=file)


if __name__ == "__main__":
    main()
