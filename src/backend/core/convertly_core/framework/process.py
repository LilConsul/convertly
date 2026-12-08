"""Running external programs (ffmpeg, LibreOffice, ...) from a converter.

`run_tool` is the only way converters should start a program: an argument list (never a shell
string), no stdin, captured output, and a timeout that kills the program together with every
process it started.
"""

import contextlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from convertly_core.core_settings import get_settings
from convertly_core.errors import (
    ConversionCancelledError,
    ConversionFailedError,
    MissingToolError,
    ToolTimeoutError,
)
from convertly_core.framework.cancel import is_cancelled

if TYPE_CHECKING:
    from collections.abc import Sequence

_STDERR_TAIL = 500  # characters of stderr kept in a failure message
_REAP_SECONDS = 5  # how long to wait for a killed tree to release its pipes
_POLL_SECONDS = 0.25  # how often a running program's cancel check is polled
_NEW_GROUP_FLAGS = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0


def run_tool(
    args: Sequence[str | os.PathLike[str]],
    *,
    timeout: float | None = None,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run a program and wait for it to finish.

    Args:
        args: The program and its arguments, e.g. ``["ffmpeg", "-i", src, out]``.
        timeout: Seconds before the program is killed; defaults to ``tool_timeout_seconds``.
        cwd: Working directory for the program.

    Returns:
        The finished process, with ``stdout`` and ``stderr`` as bytes.

    Raises:
        ValueError: `args` is empty.
        MissingToolError: The program is not installed (not found on PATH).
        ToolTimeoutError: The program ran past the timeout; it and its children were killed.
        ConversionCancelledError: The conversion was cancelled (see `cancel_scope`) while the
            program ran; it and its children were killed.
        ConversionFailedError: The program exited with a non-zero code.
    """
    argv = [os.fspath(a) for a in args]
    if not argv:
        raise ValueError("run_tool needs a program to run")
    name = Path(argv[0]).name
    limit = get_settings().tool_timeout_seconds if timeout is None else timeout
    try:
        proc = subprocess.Popen(  # noqa: S603 - an argument list, never a shell
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            # Lead a new process group, so the whole tree can be killed on timeout.
            creationflags=_NEW_GROUP_FLAGS,
            start_new_session=sys.platform != "win32",
        )
    except FileNotFoundError:
        raise MissingToolError(f"{name} is not installed (not found on PATH)") from None
    with proc:
        stdout, stderr = _wait(proc, name, limit)
    if proc.returncode != 0:
        tail = stderr.decode(errors="replace").strip()[-_STDERR_TAIL:]
        raise ConversionFailedError(f"{name} exited with code {proc.returncode}: {tail}")
    return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)


def _wait(proc: subprocess.Popen[bytes], name: str, limit: float) -> tuple[bytes, bytes]:
    """Wait for `proc` in short steps, killing its tree on a timeout or a cancel."""
    deadline = time.monotonic() + limit
    while True:
        step = min(_POLL_SECONDS, max(deadline - time.monotonic(), 0))
        try:
            return proc.communicate(timeout=step)
        except subprocess.TimeoutExpired:
            pass
        if time.monotonic() >= deadline:
            _kill_tree(proc)
            raise ToolTimeoutError(f"{name} ran longer than {limit:g} s and was stopped")
        if is_cancelled():
            _kill_tree(proc)
            raise ConversionCancelledError(f"{name} was stopped: the conversion was cancelled")


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Kill `proc` and every process it started, then reap it."""
    if sys.platform == "win32":
        taskkill = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "taskkill.exe"
        subprocess.run(  # noqa: S603 - fixed program, pid from Popen
            [taskkill, "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False
        )
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    proc.kill()  # in case the group kill missed it; a no-op once it has exited
    # A child that escaped the group may hold the pipes open; `with proc` closes them then.
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.communicate(timeout=_REAP_SECONDS)
