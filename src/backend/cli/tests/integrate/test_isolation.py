"""No CLI test may reach the developer's real menu, record or data folder."""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from convertly_cli.completion.install import data_dir


def _data_dir_of_a_process():
    code = "from convertly_cli.completion.install import data_dir; print(ascii(str(data_dir())))"
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    return Path(ast.literal_eval(run.stdout.strip()))


@pytest.fixture(scope="module")
def module_wide():
    """The data folder before any per-test fixture ran: in this process and in one it starts."""
    return data_dir(), _data_dir_of_a_process()


def test_a_wider_fixture_gets_no_real_data_folder_either(module_wide, tmp_path_factory):
    for folder in module_wide:
        assert folder.is_relative_to(tmp_path_factory.getbasetemp())


def test_the_data_folder_is_the_tests_own(tmp_path):
    assert data_dir().is_relative_to(tmp_path)


def test_processes_started_by_a_test_get_the_same_data_folder():
    assert _data_dir_of_a_process() == data_dir()


if sys.platform == "win32":

    def test_the_real_registry_is_refused():
        from convertly_cli.integrate import windows

        with pytest.raises(AssertionError, match="real registry"):
            windows.WinRegistry()
