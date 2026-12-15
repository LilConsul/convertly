"""No CLI test may reach the developer's real menu, record or data folder."""

import subprocess
import sys

import pytest

from convertly_cli.completion.install import data_dir


def test_the_data_folder_is_the_tests_own(tmp_path):
    assert data_dir().is_relative_to(tmp_path)


def test_processes_started_by_a_test_get_the_same_data_folder():
    code = "from convertly_cli.completion.install import data_dir; print(ascii(str(data_dir())))"
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert run.stdout.strip() == ascii(str(data_dir()))


if sys.platform == "win32":

    def test_the_real_registry_is_refused():
        from convertly_cli.integrate import windows

        with pytest.raises(AssertionError, match="real registry"):
            windows.WinRegistry()
