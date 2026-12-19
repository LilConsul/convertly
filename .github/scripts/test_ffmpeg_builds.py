"""Tests for ffmpeg_builds.py."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from ffmpeg_builds import TAGS, BuildsError, builds, render

DEFINITIONS = """
__version__ = "0.8.2"
FNAME_PER_PLATFORM = {
    "macos-aarch64": "ffmpeg-macos-aarch64-v9.0",
    "macos-x86_64": "ffmpeg-macos-x86_64-v9.0.2",
    "windows-x86_64": "ffmpeg-win-x86_64-v9.0.2.exe",
    "windows-aarch64": "ffmpeg-win-aarch64-v9.0.1.exe",
    "windows-i686": "ffmpeg-win32-v4.2.2.exe",  # Windows 7+
    "linux-aarch64": "ffmpeg-linux-aarch64-v9.0.2",
    "linux-x86_64": "ffmpeg-linux-x86_64-v9.0.2",
}
"""


def _file(tag):
    name = f"imageio_ffmpeg-0.8.2-py3-none-{tag}.whl"
    return {
        "filename": name,
        "size": 10,
        "digests": {"sha256": "ab" * 32},
        "url": f"https://files.pythonhosted.org/{name}",
        "packagetype": "bdist_wheel",
    }


TAG_NAMES = ["win_amd64", "win_arm64", "win32", "macosx_10_13_x86_64", "macosx_12_0_arm64"]
TAG_NAMES += ["manylinux_2_28_x86_64", "manylinux_2_28_aarch64"]


def test_six_builds_without_32_bit_windows():
    found = builds([_file(tag) for tag in TAG_NAMES], DEFINITIONS)
    assert list(found) == list(TAGS)
    assert len(found) == 6
    assert all("win32" not in build.url for build in found.values())
    assert found["windows-x86_64"].url.endswith("win_amd64.whl")
    assert found["windows-x86_64"].version == "9.0.2"
    assert found["macos-aarch64"].version == "9.0"


def test_missing_wheel_is_an_error():
    with pytest.raises(BuildsError, match="linux-aarch64"):
        builds([_file(tag) for tag in TAG_NAMES[:-1]], DEFINITIONS)


def test_unknown_version_is_an_error():
    with pytest.raises(BuildsError, match="version"):
        builds([_file(tag) for tag in TAG_NAMES], "FNAME_PER_PLATFORM = {}")


def test_rendered_module_holds_the_builds():
    found = builds([_file(tag) for tag in TAG_NAMES], DEFINITIONS)
    scope: dict[str, object] = {"__name__": "builds"}
    exec(render(found, "0.8.2"), scope)  # noqa: S102 - our own output
    ffmpeg = scope["FFMPEG"]
    assert isinstance(ffmpeg, dict)
    assert ffmpeg["linux-x86_64"].sha256 == "ab" * 32
