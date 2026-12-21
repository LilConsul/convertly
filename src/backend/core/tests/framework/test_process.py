import io
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from pydantic import ByteSize

from convertly_core.core_settings import CoreSettings
from convertly_core.errors import (
    ConversionCancelledError,
    ConversionFailedError,
    InputTooLargeError,
    MissingToolError,
    ToolTimeoutError,
)
from convertly_core.framework import process
from convertly_core.framework.cancel import cancel_scope
from convertly_core.framework.process import limited_argv, remove_tree, run_tool

PY = sys.executable


def test_returns_completed_process_with_output(tmp_path):
    result = run_tool([PY, "-c", "print('hi')"], cwd=tmp_path)
    assert isinstance(result, subprocess.CompletedProcess)
    assert result.returncode == 0
    assert result.stdout.strip() == b"hi"


def test_accepts_paths(tmp_path):
    script = tmp_path / "s.py"
    script.write_text("import sys; sys.stdout.write('ok')")
    assert run_tool([PY, script]).stdout == b"ok"


def test_runs_in_cwd(tmp_path):
    out = run_tool([PY, "-c", "import pathlib; print(pathlib.Path.cwd())"], cwd=tmp_path)
    assert out.stdout.decode().strip() == str(tmp_path)


def test_nonzero_exit_is_conversion_failed_with_stderr():
    code = "import sys; sys.stderr.write('bad input'); sys.exit(3)"
    with pytest.raises(ConversionFailedError, match=r"exited with code 3.*bad input"):
        run_tool([PY, "-c", code])


def test_missing_program_is_missing_tool():
    with pytest.raises(MissingToolError, match="no-such-tool-xyz"):
        run_tool(["no-such-tool-xyz", "--version"])


def test_empty_args_rejected():
    with pytest.raises(ValueError, match="program"):
        run_tool([])


def test_timeout_raises_timeout_error():
    start = time.monotonic()
    with pytest.raises(ToolTimeoutError, match=r"0\.5") as exc:
        run_tool([PY, "-c", "import time; time.sleep(30)"], timeout=0.5)
    assert exc.value.code == "timeout"
    assert time.monotonic() - start < 10


def test_default_timeout_comes_from_settings(use_core_settings):
    use_core_settings(CoreSettings(tool_timeout_seconds=0.5))
    with pytest.raises(ToolTimeoutError):
        run_tool([PY, "-c", "import time; time.sleep(30)"])


@pytest.mark.slow
def test_timeout_kills_the_whole_process_tree(tmp_path):
    marker = tmp_path / "grandchild-survived"
    grandchild = (
        f"import time, pathlib; time.sleep(2); pathlib.Path({str(marker)!r}).write_text('x')"
    )
    parent = (
        "import subprocess, sys, time;"
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}]);"
        "time.sleep(30)"
    )
    with pytest.raises(ToolTimeoutError):
        run_tool([PY, "-c", parent], timeout=1)
    time.sleep(3)
    assert not marker.exists()


def test_run_tool_kills_the_tree_when_cancelled():
    start = time.monotonic()

    def cancelled():
        return time.monotonic() - start > 0.2

    with cancel_scope(cancelled), pytest.raises(ConversionCancelledError):
        run_tool([PY, "-c", "import time; time.sleep(30)"])
    assert time.monotonic() - start < 10  # killing takes 2-3 s on a busy Windows machine


def test_run_tool_without_a_cancel_still_finishes():
    with cancel_scope(lambda: False):
        assert run_tool([PY, "-c", "print('hi')"]).stdout.strip() == b"hi"


def test_limited_argv_linux():
    argv = limited_argv(
        ["ffmpeg", "-i", "a"], memory=1_000_000_000, cpu_seconds=299.5, platform="linux"
    )
    assert argv == ["prlimit", "--as=1000000000", "--cpu=300:305", "--", "ffmpeg", "-i", "a"]


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_limited_argv_elsewhere(platform):
    assert limited_argv(["x"], memory=1, cpu_seconds=1, platform=platform) == ["x"]


def test_no_memory_limit_no_prefix():
    assert limited_argv(["x"], memory=None, cpu_seconds=1, platform="linux") == ["x"]


def test_tool_gets_private_home_and_tmp(tmp_path):
    code = (
        "import os, sys;"
        "print(*(os.environ[k] for k in "
        "(('TMP', 'TEMP') if sys.platform == 'win32' else ('HOME', 'TMPDIR'))), sep='\\n')"
    )
    first = run_tool([PY, "-c", code], cwd=tmp_path).stdout.decode().split()
    second = run_tool([PY, "-c", code], cwd=tmp_path).stdout.decode().split()
    assert first[0] == first[1]
    assert Path(first[0]).parent == tmp_path
    assert first[0] != second[0]
    assert not Path(first[0]).exists()
    assert list(tmp_path.iterdir()) == []


def test_private_home_is_removed_after_a_failure(tmp_path):
    with pytest.raises(ConversionFailedError):
        run_tool([PY, "-c", "import sys; sys.exit(2)"], cwd=tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform != "linux", reason="prlimit")
def test_memory_kill_message_names_limit(use_core_settings):
    use_core_settings(CoreSettings(tool_memory_limit=ByteSize(200_000_000)))
    with pytest.raises(ConversionFailedError, match=r"memory limit 200000000 bytes") as exc:
        run_tool([PY, "-c", "x = bytearray(1_000_000_000); print(len(x))"])
    assert "out of memory" in str(exc.value)


def test_missing_tool_still_reported_with_prefix(use_core_settings):
    use_core_settings(CoreSettings(tool_memory_limit=ByteSize(200_000_000)))
    with pytest.raises(MissingToolError, match="no-such-tool-xyz") as exc:
        run_tool(["no-such-tool-xyz", "--version"])
    assert "prlimit" not in str(exc.value)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_cpu_limit_death_is_a_timeout(monkeypatch):
    monkeypatch.setattr(process, "limited_argv", lambda argv, **_: argv)
    code = "import os, signal; os.kill(os.getpid(), signal.SIGXCPU)"
    with pytest.raises(ToolTimeoutError):
        run_tool([PY, "-c", code])


@pytest.mark.skipif(sys.platform != "linux", reason="prlimit")
def test_cpu_limit_kill_is_a_timeout_not_out_of_memory(use_core_settings, monkeypatch):
    use_core_settings(CoreSettings(tool_memory_limit=ByteSize(2_000_000_000)))
    original = process.limited_argv
    # A 1 s CPU limit with the default 300 s wall timeout, so only the CPU limit can fire.

    def one_cpu_second(argv: list[str], *, memory: int | None, **_: object) -> list[str]:
        return original(argv, memory=memory, cpu_seconds=1)

    monkeypatch.setattr(process, "limited_argv", one_cpu_second)
    with pytest.raises(ToolTimeoutError, match="of CPU") as exc:
        run_tool([PY, "-c", "while True: pass"])
    assert "memory" not in str(exc.value)


def test_lines_arrive_while_it_runs():
    code = "import time; print('a', flush=True); time.sleep(1); print('b')"
    seen: list[tuple[str, float]] = []
    done = run_tool([PY, "-c", code], on_line=lambda line: seen.append((line, time.monotonic())))
    assert [line for line, _ in seen] == ["a", "b"]
    assert seen[1][1] - seen[0][1] > 0.5
    assert done.stdout == b""


def test_ok_codes():
    argv = [PY, "-c", "import sys; sys.stderr.write('info'); sys.exit(1)"]
    done = run_tool(argv, ok_codes=(0, 1))
    assert (done.returncode, done.stderr) == (1, b"info")
    with pytest.raises(ConversionFailedError):
        run_tool(argv)


def test_cpu_seconds_is_separate(monkeypatch):
    recorded = []

    def record(argv, *, memory, cpu_seconds):  # noqa: ARG001 - the signature of limited_argv
        recorded.append(cpu_seconds)
        return argv

    monkeypatch.setattr(process, "limited_argv", record)
    run_tool([PY, "-c", ""], timeout=10, cpu_seconds=40)
    run_tool([PY, "-c", ""], timeout=10)
    assert recorded == [40, 10]


def _grows(path: Path) -> str:
    """A program that prints a line and adds a byte to `path` every 0.1 s, for 30 s."""
    return (
        "import time\n"
        "for _ in range(300):\n"
        f"    open({str(path)!r}, 'ab').write(b'x')\n"
        "    print('tick', flush=True)\n"
        "    time.sleep(0.1)\n"
    )


def _assert_stopped(path: Path) -> None:
    size = path.stat().st_size
    time.sleep(1)
    assert path.stat().st_size == size


@pytest.mark.parametrize("error", [InputTooLargeError("too long"), KeyboardInterrupt()])
def test_error_in_callback_kills_the_program(tmp_path, error):
    log = tmp_path / "log"

    def stop(_line: str) -> None:
        raise error

    with pytest.raises(type(error)):
        run_tool([PY, "-c", _grows(log)], on_line=stop)
    _assert_stopped(log)


def test_ctrl_c_without_callback_kills_the_program(tmp_path):
    log = tmp_path / "log"

    def interrupted() -> bool:
        if log.exists():
            raise KeyboardInterrupt
        return False

    start = time.monotonic()
    with cancel_scope(interrupted), pytest.raises(KeyboardInterrupt):
        run_tool([PY, "-c", _grows(log)])
    assert time.monotonic() - start < 15  # stopped, not waited for
    _assert_stopped(log)


def test_timeout_with_on_line_while_lines_keep_coming():
    start = time.monotonic()
    with pytest.raises(ToolTimeoutError, match=r"0\.5"):
        run_tool([PY, "-c", "while True: print('x')"], timeout=0.5, on_line=lambda _: None)
    assert time.monotonic() - start < 10


def test_cancel_with_on_line(tmp_path):
    log = tmp_path / "log"
    with cancel_scope(log.exists), pytest.raises(ConversionCancelledError):
        run_tool([PY, "-c", _grows(log)], on_line=lambda _: None)
    _assert_stopped(log)


def _closed_pipe():
    pipe = io.BytesIO(b"late line\n")
    pipe.close()
    return pipe


def test_line_reader_ends_quietly_on_a_closed_pipe():
    # run_tool closes the pipes of a stopped program without waiting for its readers
    lines: queue.SimpleQueue[str | None] = queue.SimpleQueue()
    process._read_lines(_closed_pipe(), lines)
    assert lines.get_nowait() is None


def test_error_reader_ends_quietly_on_a_closed_pipe():
    errors: list[bytes] = []
    process._read_errors(_closed_pipe(), errors)
    assert errors == []


def test_failure_with_on_line_keeps_stderr():
    code = "import sys; print('x'); sys.stderr.write('bad input'); sys.exit(3)"
    with pytest.raises(ConversionFailedError, match=r"exited with code 3.*bad input"):
        run_tool([PY, "-c", code], on_line=lambda _: None)


def test_large_stderr_with_on_line():
    code = "import sys; sys.stderr.write('e' * 1_000_000); print('end')"
    seen: list[str] = []
    done = run_tool([PY, "-c", code], on_line=seen.append, timeout=30)
    assert seen == ["end"]
    assert len(done.stderr) == 1_000_000


if sys.platform == "win32":  # the flags exist nowhere else

    def test_tools_and_taskkill_open_no_console_window(monkeypatch):
        flags = {}
        real = subprocess.Popen

        def popen(argv, *args, creationflags=0, **kwargs):
            flags[Path(argv[0]).stem.lower()] = creationflags
            return real(argv, *args, creationflags=creationflags, **kwargs)

        monkeypatch.setattr(
            subprocess, "Popen", popen
        )  # `subprocess.run` starts taskkill through it
        with pytest.raises(ToolTimeoutError):
            run_tool([PY, "-c", "import time; time.sleep(30)"], timeout=0.2)
        assert flags["python"] & subprocess.CREATE_NO_WINDOW
        assert flags["python"] & subprocess.CREATE_NEW_PROCESS_GROUP
        assert flags["taskkill"] & subprocess.CREATE_NO_WINDOW


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows locks an open file")
def test_remove_tree_waits_for_a_killed_program_to_let_go(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    held = (work / "half.webm").open("wb")
    release = threading.Timer(0.2, held.close)
    release.start()
    remove_tree(work)
    release.join()
    assert not work.exists()


def test_remove_tree_gives_up_quietly(tmp_path, monkeypatch):
    def locked(_folder: object, *, ignore_errors: bool = False) -> None:
        if not ignore_errors:
            raise PermissionError(32, "in use")

    monkeypatch.setattr(process.shutil, "rmtree", locked)
    monkeypatch.setattr(process, "_REMOVE_SECONDS", 0.1)
    remove_tree(tmp_path)


def test_remove_tree_of_a_missing_folder(tmp_path):
    remove_tree(tmp_path / "gone")


@pytest.mark.parametrize("limited", [True, False])
def test_one_malloc_arena_under_a_memory_limit(use_core_settings, monkeypatch, limited):
    """glibc reserves address space per thread, which `prlimit --as` counts."""
    monkeypatch.delenv("MALLOC_ARENA_MAX", raising=False)
    use_core_settings(CoreSettings(tool_memory_limit=ByteSize(2_000_000_000) if limited else None))
    code = "import os; print(os.environ.get('MALLOC_ARENA_MAX'))"
    assert run_tool([PY, "-c", code]).stdout.split() == [b"1" if limited else b"None"]


def test_memory_error_far_from_the_end_of_stderr(use_core_settings):
    """x264 says it ran out of memory first, then ffmpeg adds a page of other errors."""
    use_core_settings(CoreSettings(tool_memory_limit=ByteSize(2_000_000_000)))
    code = (
        "import sys; sys.exit('x264 [error]: malloc of size 26453440 failed' "
        "+ chr(10) + 'Generic error in an external library ' * 50)"
    )
    with pytest.raises(ConversionFailedError, match="ran out of memory"):
        run_tool([PY, "-c", code])
