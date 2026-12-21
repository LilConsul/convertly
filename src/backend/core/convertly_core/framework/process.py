"""Running external programs (ffmpeg, LibreOffice, ...) from a converter.

`run_tool` is the only way converters should start a program: an argument list (never a shell
string), no stdin, captured output, and a timeout that kills the program together with every
process it started.
"""

import contextlib
import math
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from convertly_core.core_settings import core_settings
from convertly_core.errors import (
    ConversionCancelledError,
    ConversionFailedError,
    MissingToolError,
    ToolTimeoutError,
)
from convertly_core.framework.cancel import is_cancelled

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence
    from typing import IO

_STDERR_TAIL = 500  # characters of stderr kept in a failure message
_REAP_SECONDS = 5  # how long to wait for a killed tree to release its pipes
_CPU_HARD_MARGIN = 5  # seconds between the CPU soft limit (SIGXCPU) and the hard one (SIGKILL)
_REMOVE_SECONDS = 2  # how long a folder may stay locked before it is left behind
_POLL_SECONDS = 0.25  # how often a running program's cancel check is polled
# How programs say that an allocation failed. ffmpeg adds many lines after it.
_NO_MEMORY = re.compile(r"memory allocation error|malloc of size \d+ failed", re.IGNORECASE)
# A console program started by a program without a console (`convertlyw`) would open a window.
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
_NEW_GROUP = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0


def run_tool(  # noqa: PLR0913 - one keyword per way to run a program
    args: Sequence[str | os.PathLike[str]],
    *,
    timeout: float | None = None,
    cwd: Path | None = None,
    cpu_seconds: float | None = None,
    ok_codes: Collection[int] = (0,),
    on_line: Callable[[str], None] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run a program and wait for it to finish.

    Args:
        args: The program and its arguments, e.g. ``["ffmpeg", "-i", src, out]``.
        timeout: Seconds before the program is killed; defaults to ``tool_timeout_seconds``.
        cwd: Working directory for the program.
        cpu_seconds: CPU time of all its threads together before it is stopped (see
            `limited_argv`); defaults to `timeout`. A program that keeps N cores busy needs
            N times its timeout.
        ok_codes: Exit codes that are not a failure.
        on_line: Gets each line of stdout while the program runs, in the calling thread. An
            error it raises stops the program and propagates.

    Returns:
        The finished process, with ``stdout`` and ``stderr`` as bytes; ``stdout`` is empty with
        `on_line`.

    Raises:
        ValueError: `args` is empty.
        MissingToolError: The program is not installed (not found on PATH).
        ToolTimeoutError: The program ran past the timeout; it and its children were killed.
        ConversionCancelledError: The conversion was cancelled (see `cancel_scope`) while the
            program ran; it and its children were killed.
        ConversionFailedError: The program exited with a code that is not in `ok_codes`.
    """
    argv = [os.fspath(a) for a in args]
    if not argv:
        raise ValueError("run_tool needs a program to run")
    name = Path(argv[0]).name
    limit = core_settings.tool_timeout_seconds if timeout is None else timeout
    memory = core_settings.tool_memory_limit
    memory_bytes = None if memory is None else int(memory)
    cpu_limit = limit if cpu_seconds is None else cpu_seconds
    prefixed = limited_argv(argv, memory=memory_bytes, cpu_seconds=cpu_limit)
    if prefixed != argv and not _on_path(argv[0], cwd):
        # Checked here: with the prlimit prefix, a missing program would look like a missing prlimit.
        raise MissingToolError(f"{name} is not installed (not found on PATH)")
    home = Path(tempfile.mkdtemp(prefix="tool-", dir=cwd))
    try:
        proc = _start(prefixed, name, cwd, _private_env(home, limited=memory is not None))
        with proc:
            try:
                if on_line is None:
                    stdout, stderr = _wait(proc, name, limit)
                else:
                    stdout, stderr = b"", _stream(proc, name, limit, on_line)
            except BaseException:  # Ctrl+C too: the program is in a group of its own and misses it
                _kill_tree(proc, streamed=on_line is not None)
                raise
        if proc.returncode not in ok_codes:
            _raise_exit(proc.returncode, stderr, name, cpu_limit, memory_bytes)
        return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
    finally:
        remove_tree(home)


def remove_tree(folder: Path) -> None:
    """Delete a work folder; one that stays locked is left behind.

    Windows may keep the files of a program that was just killed open for a few milliseconds, so a
    single try would leave its half-written output in the temp folder.
    """
    deadline = time.monotonic() + _REMOVE_SECONDS
    while True:
        try:
            shutil.rmtree(folder)
        except FileNotFoundError:
            return
        except OSError:
            if time.monotonic() >= deadline:
                shutil.rmtree(folder, ignore_errors=True)  # at least what is not locked
                return
            time.sleep(0.02)
        else:
            return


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


def _private_env(home: Path, *, limited: bool) -> dict[str, str]:
    """The environment with a throwaway home and temp dir, so a tool never writes elsewhere.

    `limited`: there is a memory limit. It counts reserved addresses, and glibc reserves 64 MB or
    more for every thread that allocates, used or not, unless they share one arena.
    """
    env = {**os.environ, **({"MALLOC_ARENA_MAX": "1"} if limited else {})}
    if sys.platform == "win32":
        return {**env, "TMP": str(home), "TEMP": str(home)}
    return {**env, "HOME": str(home), "TMPDIR": str(home)}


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


def _raise_exit(
    returncode: int, stderr: bytes, name: str, limit: float, memory: int | None
) -> NoReturn:
    """Raise the error that fits a failed program's exit status."""
    if sys.platform != "win32" and returncode == -signal.SIGXCPU:
        raise ToolTimeoutError(f"{name} used more than {math.ceil(limit)} s of CPU and was stopped")
    text = stderr.decode(errors="replace").strip()
    tail = text[-_STDERR_TAIL:]
    if memory is not None and (
        returncode < 0 or "memory" in tail.lower() or _NO_MEMORY.search(text) is not None
    ):
        raise ConversionFailedError(f"{name} ran out of memory (memory limit {memory} bytes)")
    raise ConversionFailedError(f"{name} exited with code {returncode}: {tail}")


def _check_running(name: str, limit: float, deadline: float) -> None:
    """Raise when the program is out of time or its conversion was cancelled."""
    if time.monotonic() >= deadline:
        raise ToolTimeoutError(f"{name} ran longer than {limit:g} s and was stopped")
    if is_cancelled():
        raise ConversionCancelledError(f"{name} was stopped: the conversion was cancelled")


def _step(deadline: float) -> float:
    return min(_POLL_SECONDS, max(deadline - time.monotonic(), 0))


def _wait(proc: subprocess.Popen[bytes], name: str, limit: float) -> tuple[bytes, bytes]:
    """Wait for `proc` in short steps and return its output."""
    deadline = time.monotonic() + limit
    while True:
        try:
            return proc.communicate(timeout=_step(deadline))
        except subprocess.TimeoutExpired:
            _check_running(name, limit, deadline)


def _stream(
    proc: subprocess.Popen[bytes], name: str, limit: float, on_line: Callable[[str], None]
) -> bytes:
    """Pass the stdout lines of `proc` to `on_line` as they come; return its stderr.

    Each pipe has its own thread, so a full one never blocks the program.
    """
    deadline = time.monotonic() + limit
    lines: queue.SimpleQueue[str | None] = queue.SimpleQueue()
    errors: list[bytes] = []
    if proc.stdout is None or proc.stderr is None:
        raise ValueError("streaming needs both pipes")
    readers = [
        threading.Thread(target=_read_lines, args=(proc.stdout, lines), daemon=True),
        threading.Thread(target=_read_errors, args=(proc.stderr, errors), daemon=True),
    ]
    for reader in readers:
        reader.start()
    while True:
        _check_running(name, limit, deadline)
        with contextlib.suppress(queue.Empty):
            line = lines.get(timeout=_step(deadline))
            if line is None:
                break
            on_line(line)
    while proc.poll() is None or readers[1].is_alive():
        _check_running(name, limit, deadline)
        readers[1].join(_step(deadline))
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=_step(deadline))
    return b"".join(errors)


# Once a streamed program is stopped (timeout, cancel, Ctrl+C), `run_tool` kills it and closes its
# pipes without waiting for these threads, as a child that escaped the kill may hold them open. A
# read after that raises ValueError (or OSError); the reader ends quietly instead.


def _read_lines(pipe: IO[bytes], lines: queue.SimpleQueue[str | None]) -> None:
    """Put each line of `pipe` on `lines`, then None."""
    with contextlib.suppress(ValueError, OSError):
        for line in pipe:
            lines.put(line.decode(errors="replace").rstrip("\r\n"))
    lines.put(None)


def _read_errors(pipe: IO[bytes], errors: list[bytes]) -> None:
    """Append all of `pipe` to `errors`."""
    with contextlib.suppress(ValueError, OSError):
        errors.append(pipe.read())


def _kill_tree(proc: subprocess.Popen[bytes], *, streamed: bool = False) -> None:
    """Kill `proc` and every process it started, then reap it.

    `streamed`: the threads of `_stream` read its pipes, so only wait for it here.
    """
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
        if streamed:
            proc.wait(timeout=_REAP_SECONDS)
        else:
            proc.communicate(timeout=_REAP_SECONDS)
