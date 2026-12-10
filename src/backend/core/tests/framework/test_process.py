import subprocess
import sys
import time

import pytest

from convertly_core.core_settings import CoreSettings
from convertly_core.errors import (
    ConversionCancelledError,
    ConversionFailedError,
    MissingToolError,
    ToolTimeoutError,
)
from convertly_core.framework.cancel import cancel_scope
from convertly_core.framework.process import run_tool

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
    assert time.monotonic() - start < 2


def test_run_tool_without_a_cancel_still_finishes():
    with cancel_scope(lambda: False):
        assert run_tool([PY, "-c", "print('hi')"]).stdout.strip() == b"hi"
