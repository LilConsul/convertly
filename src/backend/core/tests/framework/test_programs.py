"""Where programs are found: the setting, PATH, then convertly's own copy."""

import os
import sys
from pathlib import Path

import pytest

from convertly_core.core_settings import CoreSettings
from convertly_core.framework.programs import (
    Found,
    ProgramPathError,
    locate,
    managed_path,
    tools_dir,
)


def make_program(folder: Path, name: str = "ffmpeg") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (f"{name}.exe" if sys.platform == "win32" else name)
    path.write_bytes(b"program")
    path.chmod(0o755)
    return path


@pytest.fixture
def on_path(tmp_path, monkeypatch):
    """The only PATH folder, empty; convertly's own folder is empty too."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.setenv("CONVERTLY_TOOLS_DIR", str(tmp_path / "tools"))
    return folder


def test_setting_wins(on_path, tmp_path, use_core_settings):
    make_program(on_path)
    setting = make_program(tmp_path / "custom")
    use_core_settings(CoreSettings(ffmpeg_path=setting))
    assert locate("ffmpeg") == Found(setting, "setting")


def test_path_before_managed(on_path):
    program = make_program(on_path)
    make_program(managed_path("ffmpeg").parent)
    found = locate("ffmpeg")
    assert found is not None
    assert (os.path.normcase(found.path), found.origin) == (os.path.normcase(program), "path")


@pytest.mark.usefixtures("on_path")
def test_managed_is_the_fallback():
    program = make_program(managed_path("ffmpeg").parent)
    assert locate("ffmpeg") == Found(program, "managed")


@pytest.mark.usefixtures("on_path")
def test_nothing_found():
    assert locate("ffmpeg") is None


@pytest.mark.usefixtures("on_path")
def test_current_folder_is_never_searched(tmp_path):
    make_program(tmp_path)  # every core test runs in tmp_path
    assert locate("ffmpeg") is None


def test_a_copy_in_the_current_folder_does_not_hide_path(on_path, tmp_path, monkeypatch):
    # Some shells set this, and then Windows skips the current folder by itself.
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    make_program(tmp_path)
    program = make_program(on_path)
    found = locate("ffmpeg")
    assert found is not None
    assert os.path.normcase(found.path) == os.path.normcase(program)


@pytest.mark.usefixtures("on_path")
def test_relative_path_entries_are_skipped(tmp_path, monkeypatch):
    make_program(tmp_path)
    monkeypatch.setenv("PATH", ".")
    assert locate("ffmpeg") is None


def test_broken_setting_is_an_error(on_path, tmp_path, use_core_settings):
    make_program(on_path)
    use_core_settings(CoreSettings(ffmpeg_path=tmp_path / "gone"))
    with pytest.raises(ProgramPathError, match="CONVERTLY_FFMPEG_PATH points to"):
        locate("ffmpeg")


@pytest.mark.parametrize(
    ("platform", "env", "expected"),
    [
        ("win32", {"LOCALAPPDATA": "/base"}, Path("/base/convertly/tools")),
        ("darwin", {}, Path.home() / "Library/Application Support/convertly/tools"),
        ("linux", {}, Path.home() / ".local/share/convertly/tools"),
        ("linux", {"XDG_DATA_HOME": "relative"}, Path.home() / ".local/share/convertly/tools"),
        ("linux", {"CONVERTLY_TOOLS_DIR": "/mine"}, Path("/mine")),
    ],
)
def test_tools_dir(monkeypatch, platform, env, expected):
    monkeypatch.setattr(sys, "platform", platform)
    assert tools_dir(env) == expected
