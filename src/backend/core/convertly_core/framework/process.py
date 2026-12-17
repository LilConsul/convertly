"""Running external programs (ffmpeg, LibreOffice, ...) from a converter.

`run_tool` is the only way converters should start a program: an argument list (never a shell
string), no stdin, captured output, and a timeout that kills the program together with every
process it started.
"""

import contextlib
import math
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

from convertly_core.core_settings import core_settings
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
_CPU_HARD_MARGIN = 5  # seconds between the CPU soft limit (SIGXCPU) and the hard one (SIGKILL)
_POLL_SECONDS = 0.25  # how often a running program's cancel check is polled
# A console program started by a program without a console (`convertlyw`) would open a window.
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
_NEW_GROUP = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0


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
    limit = core_settings.tool_timeout_seconds if timeout is None else timeout
    memory = core_settings.tool_memory_limit
    memory_bytes = None if memory is None else int(memory)
    prefixed = limited_argv(argv, memory=memory_bytes, cpu_seconds=limit)
    if prefixed != argv and not _on_path(argv[0], cwd):
        # Checked here: with the prlimit prefix, a missing program would look like a missing prlimit.
        raise MissingToolError(f"{name} is not installed (not found on PATH)")
    home = Path(tempfile.mkdtemp(prefix="tool-", dir=cwd))
    try:
        proc = _start(prefixed, name, cwd, _private_env(home))
        with proc:
            stdout, stderr = _wait(proc, name, limit)
        _check_exit(proc.returncode, stderr, name, limit, memory_bytes)
        return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
    finally:
        shutil.rmtree(home, ignore_errors=True)


def limited_argv(
    argv: list[str], *, memory: int | None, cpu_seconds: float, platform: str = sys.platform
) -> list[str]:
    """Prefix `argv` with ``prlimit`` so the program gets an address-space and a CPU limit.

    Only on Linux and only when a memory limit is set; elsewhere (Windows, macOS: the CLI) the
    program runs without limits.

    ``RLIMIT_CPU`` counts the CPU time of all the program's threads, so a tool that keeps N cores busy
    reaches ``--cpu`` (= the timeout) after about ``timeout / N`` wall seconds.
    """
    if memory is None or not platform.startswith("linux"):
        return argv
    soft = math.ceil(cpu_seconds)
    # soft:hard, so SIGXCPU arrives first; equal limits would make the kernel send SIGKILL.
    return ["prlimit", f"--as={memory}", f"--cpu={soft}:{soft + _CPU_HARD_MARGIN}", "--", *argv]


def _on_path(program: str, cwd: Path | None) -> bool:
    """Whether `program` exists, as a path relative to `cwd` or on PATH."""
    path = Path(program)
    if cwd is not None and path.parent != Path() and not path.is_absolute():
        program = os.fspath(cwd / path)
    return shutil.which(program) is not None


def _private_env(home: Path) -> dict[str, str]:
    """The environment with a throwaway home and temp dir, so a tool never writes elsewhere."""
    if sys.platform == "win32":
        return {**os.environ, "TMP": str(home), "TEMP": str(home)}
    return {**os.environ, "HOME": str(home), "TMPDIR": str(home)}


def _start(
    argv: list[str], name: str, cwd: Path | None, env: dict[str, str]
) -> subprocess.Popen[bytes]:
    try:
        return subprocess.Popen(  # noqa: S603 - an argument list, never a shell
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
            # Lead a new process group, so the whole tree can be killed on timeout.
            creationflags=_NEW_GROUP | _NO_WINDOW,
            start_new_session=sys.platform != "win32",
        )
    except FileNotFoundError:
        raise MissingToolError(f"{name} is not installed (not found on PATH)") from None


def _check_exit(
    returncode: int, stderr: bytes, name: str, limit: float, memory: int | None
) -> None:
    """Raise the error that fits a finished program's exit status; return on success."""
    if returncode == 0:
        return
    if sys.platform != "win32" and returncode == -signal.SIGXCPU:
        raise ToolTimeoutError(f"{name} used more than {math.ceil(limit)} s of CPU and was stopped")
    tail = stderr.decode(errors="replace").strip()[-_STDERR_TAIL:]
    if memory is not None and (returncode < 0 or "memory" in tail.lower()):
        raise ConversionFailedError(f"{name} ran out of memory (memory limit {memory} bytes)")
    raise ConversionFailedError(f"{name} exited with code {returncode}: {tail}")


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
            [taskkill, "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            check=False,
            creationflags=_NO_WINDOW,
        )
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    proc.kill()  # in case the group kill missed it; a no-op once it has exited
    # A child that escaped the group may hold the pipes open; `with proc` closes them then.
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.communicate(timeout=_REAP_SECONDS)
