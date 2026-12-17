"""Tests for smoke_cli.py. CI runs the script itself on real packages."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from smoke_cli import SmokeError, check_windowless, find_wheels, png_bytes

ENTRY_POINTS = """\
[console_scripts]
convertly = convertly_cli.main:main

[gui_scripts]
convertlyw = convertly_cli.integrate.windowless:main
"""


@pytest.fixture
def installed(tmp_path):
    """A folder with an installed CLI, laid out as on Windows."""
    info = tmp_path / "convertly-cli" / "Lib" / "site-packages" / "convertly_cli-1.2.3.dist-info"
    info.mkdir(parents=True)
    (info / "entry_points.txt").write_text(ENTRY_POINTS, "utf-8")
    scripts = tmp_path / "convertly-cli" / "Scripts"
    scripts.mkdir()
    (scripts / "convertlyw.exe").touch()
    return tmp_path


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_check_windowless_accepts_the_program(installed, platform):
    check_windowless(installed, platform)


@pytest.mark.parametrize("text", ["", ENTRY_POINTS.partition("[gui_scripts]")[0]])
def test_check_windowless_needs_the_entry_point(installed, text):
    next(installed.rglob("entry_points.txt")).write_text(text, "utf-8")
    with pytest.raises(SmokeError, match="no convertlyw entry point"):
        check_windowless(installed, "linux")


def test_check_windowless_needs_the_program_on_windows(installed):
    next(installed.rglob("convertlyw.exe")).unlink()
    check_windowless(installed, "linux")
    with pytest.raises(SmokeError, match=r"convertlyw\.exe"):
        check_windowless(installed, "win32")


def test_find_wheels(tmp_path):
    cli = tmp_path / "convertly_cli-1.2.3-py3-none-any.whl"
    core = tmp_path / "convertly_core-1.2.3-py3-none-any.whl"
    cli.touch()
    core.touch()
    (tmp_path / "convertly_cli-1.2.3.tar.gz").touch()
    assert find_wheels(tmp_path) == (cli, core)


def test_find_wheels_refuses_leftovers(tmp_path):
    for version in ("1.2.3", "1.2.4"):
        (tmp_path / f"convertly_cli-{version}-py3-none-any.whl").touch()
        (tmp_path / f"convertly_core-{version}-py3-none-any.whl").touch()
    with pytest.raises(SmokeError, match="exactly one"):
        find_wheels(tmp_path)


def test_png_bytes_is_a_png():
    data = png_bytes(64)
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert data[16:24] == (64).to_bytes(4) * 2


def test_show_survives_a_console_without_unicode():
    """Pipx prints emoji, which a Windows console with code page 1252 cannot encode."""
    done = subprocess.run(
        [sys.executable, "-c", r"from smoke_cli import show; show('done \u2728')"],
        cwd=Path(__file__).parent,
        env=os.environ | {"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"},
        capture_output=True,
        check=False,
    )
    assert (done.returncode, done.stdout.strip()) == (0, b"done ?")
