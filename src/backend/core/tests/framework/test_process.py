import subprocess
import sys
import time
from pathlib import Path

import pytest
from pydantic import ByteSize

from convertly_core.core_settings import CoreSettings
from convertly_core.errors import (
    ConversionCancelledError,
    ConversionFailedError,
    MissingToolError,
    ToolTimeoutError,
)
from convertly_core.framework import process
from convertly_core.framework.cancel import cancel_scope
from convertly_core.framework.process import limited_argv, run_tool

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
