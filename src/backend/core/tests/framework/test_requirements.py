import subprocess
import sys
from pathlib import Path
from typing import override

import pytest

from convertly_core.core_settings import CoreSettings
from convertly_core.framework import requirements as r
from convertly_core.framework.programs import Found


def test_module_present():
    assert r.Module("json", extra="x").missing_reason() is None


def test_module_missing_uses_package_name():
    req = r.Module("no_such_mod_xyz", extra="image", package="Pillow")
    assert (
        req.missing_reason()
        == "Pillow not installed (install: make install-cli, or uv sync in src/backend)"
    )


def test_dotted_module_missing_does_not_raise():
    assert r.Module("no_such_pkg_xyz.sub", extra="x").missing_reason() is not None


def test_cairosvg_needs_native_cairo(monkeypatch):
    def missing_cairo(_name):
        raise OSError("no library called cairo")

    monkeypatch.setattr("importlib.import_module", missing_cairo)
    assert r.CAIROSVG.missing_reason() == "Install the native Cairo library for SVG rendering"
    assert "native Cairo" in r.CAIROSVG.install_hint()


def test_check_is_cached():
    calls = []

    class Counting(r.Requirement):
        @override
        def missing_reason(self):
            calls.append(1)
            return

        label = "x"
        kind = "module"

        @override
        def install_hint(self):
            return "x"

    req = Counting()
    r.check(req)
    r.check(req)
    assert len(calls) == 1
    r.clear_cache()
    r.check(req)
    assert len(calls) == 2


def test_program_found_on_path(monkeypatch):
    monkeypatch.setattr(r, "locate", lambda _: Found(Path("/usr/bin/ffmpeg"), "path"))
    assert r.Program("ffmpeg").missing_reason() is None


@pytest.mark.parametrize(
    ("os_name", "reason"),
    [
        ("windows", "ffmpeg not found on PATH (install: winget install ffmpeg)"),
        ("macos", "ffmpeg not found on PATH (install: brew install ffmpeg)"),
        ("linux", "ffmpeg not found on PATH"),
    ],
)
def test_program_missing_reason_has_install_command_for_this_os(monkeypatch, os_name, reason):
    monkeypatch.setattr(r, "locate", lambda _: None)
    monkeypatch.setattr(r, "current_os", lambda: os_name)
    req = r.Program(
        "ffmpeg", install=(("windows", "winget install ffmpeg"), ("macos", "brew install ffmpeg"))
    )
    assert req.missing_reason() == reason


def test_program_describes_itself(monkeypatch):
    monkeypatch.setattr(r, "current_os", lambda: "linux")
    req = r.Program("ffmpeg", install=(("linux", "apt install ffmpeg"),))
    assert (req.label, req.kind, req.install_hint()) == ("ffmpeg", "program", "apt install ffmpeg")
    assert hash(req) == hash(r.Program("ffmpeg", install=(("linux", "apt install ffmpeg"),)))
    assert "PATH" in r.Program("x").install_hint()


def test_current_os_maps_platform(monkeypatch):
    for platform, expected in [("win32", "windows"), ("darwin", "macos"), ("linux", "linux")]:
        monkeypatch.setattr(r.sys, "platform", platform)
        assert r.current_os() == expected


def test_program_version_first_line(monkeypatch):
    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs["timeout"]))
        return subprocess.CompletedProcess(
            cmd, 0, stdout="ffmpeg version 7.1-full Copyright (c) the developers\nbuilt with gcc\n"
        )

    monkeypatch.setattr(r, "locate", lambda _: Found(Path("/bin/ffmpeg"), "path"))
    monkeypatch.setattr(r.subprocess, "run", run)
    assert r.Program("ffmpeg", version_args=("-version",)).version() == "7.1-full"
    assert calls == [([str(Path("/bin/ffmpeg")), "-version"], 5)]


def test_program_version_none_on_error(monkeypatch):
    def run(cmd, **_):
        raise subprocess.TimeoutExpired(cmd, 5)

    monkeypatch.setattr(r, "locate", lambda _: Found(Path("/bin/ffmpeg"), "path"))
    monkeypatch.setattr(r.subprocess, "run", run)
    assert r.Program("ffmpeg").version() is None
    monkeypatch.setattr(r, "locate", lambda _: None)
    assert r.Program("ffmpeg").version() is None


def test_module_version_of_installed_package():
    version = r.Module("PIL", extra="image", package="Pillow").version()
    assert version is not None
    assert version != ""
    assert r.Module("no_such_mod_xyz", extra="image").version() is None
    assert r.Module("PIL", extra="image", package="Pillow").install_hint() == (
        "make install-cli, or uv sync in src/backend"
    )
    assert r.Module("PIL", extra="image", package="Pillow").label == "Pillow"
    assert r.Module("PIL", extra="image").kind == "module"


def test_program_version_survives_undecodable_output():
    code = "import sys; sys.stdout.buffer.write(b'\\x81\\x8d\\xff v1\\n')"
    version = r.Program(sys.executable, version_args=("-c", code)).version()
    assert version is not None
    assert version.endswith("v1")


def test_managed_program_names_our_command(monkeypatch):
    monkeypatch.setattr(r, "locate", lambda _: None)
    assert r.Program("ffmpeg", managed=True).missing_reason() == (
        "ffmpeg not found on PATH (install: convertly install ffmpeg)"
    )


def test_broken_setting_reason(tmp_path, use_core_settings):
    path = tmp_path / "gone"
    use_core_settings(CoreSettings(ffmpeg_path=path))
    req = r.Program("ffmpeg", managed=True)
    assert req.missing_reason() == (
        f"CONVERTLY_FFMPEG_PATH points to {path}, which is not a program"
    )
    assert req.version() is None


@pytest.mark.parametrize("version", ["2.9", "3.1.3", "3.1.5", "unknown", None])
def test_pandoc_refuses_old_or_unknown_versions(monkeypatch, version):
    monkeypatch.setattr(r, "locate", lambda _: Found(Path("/bin/pandoc"), "path"))
    monkeypatch.setattr(r, "locate_managed", lambda _: None)
    monkeypatch.setattr(r.Program, "_version", lambda *_: version)
    assert r.PANDOC.locate() is None
    reason = r.PANDOC.missing_reason() or ""
    assert "3.1.6" in reason
    assert "convertly install pandoc" in reason


@pytest.mark.parametrize("version", ["3.1.6", "3.1.6.1", "3.15"])
def test_pandoc_uses_compatible_managed_copy_unless_setting_is_explicit(monkeypatch, version):
    system = Found(Path("/bin/pandoc"), "path")
    own = Found(Path("/tools/pandoc"), "managed")
    monkeypatch.setattr(r, "locate", lambda _: system)
    monkeypatch.setattr(r, "locate_managed", lambda _: own)

    def run(cmd, **_):
        tag = version if cmd[0] == str(own.path) else "3.1.3"
        return subprocess.CompletedProcess(cmd, 0, stdout=f"pandoc {tag}\nFeatures: ...")

    monkeypatch.setattr(r.subprocess, "run", run)
    assert r.PANDOC.locate() == own
    assert r.PANDOC.version() == version
    monkeypatch.setattr(r, "locate", lambda _: Found(system.path, "setting"))
    assert "CONVERTLY_PANDOC_PATH" in (r.PANDOC.missing_reason() or "")
