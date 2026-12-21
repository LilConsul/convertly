import errno
import platform
import sys
import sysconfig
from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest

from cli.tests.install.conftest import PROGRAM, wheel
from convertly_cli.install import installer
from convertly_cli.install.builds import FFMPEG
from convertly_cli.install.installer import InstallError
from convertly_core.framework.programs import locate, managed_path, tools_dir


def ignore(_progress):
    pass


def temporary_files():
    return [p.name for p in tools_dir().glob(".*")]


@pytest.fixture
def old_copy():
    path = managed_path("ffmpeg")
    path.parent.mkdir(parents=True)
    path.write_bytes(b"old ffmpeg")
    path.chmod(0o755)
    return path


@pytest.mark.usefixtures("empty_path")
def test_install_places_the_program(serve, runs):
    path = installer.install(serve(wheel()), progress=ignore)
    found = locate("ffmpeg")
    assert found is not None
    assert (found.path, found.origin) == (path, "managed")
    assert path.read_bytes() == PROGRAM
    assert installer.installed_version("ffmpeg") == "9.0.2"
    assert len(runs) == 1
    assert temporary_files() == []


def test_progress_reaches_the_end(serve, runs):  # noqa: ARG001
    seen = []
    installer.install(serve(wheel()), progress=seen.append)
    assert seen[-1].fraction == 1.0
    assert {p.stage for p in seen} == {"download"}


def test_wrong_hash_never_runs_anything(serve, runs):
    build = replace(serve(wheel()), sha256="00" * 32)
    with pytest.raises(InstallError, match="does not match"):
        installer.install(build, progress=ignore)
    assert runs == []


@pytest.mark.parametrize(
    "broken", ["wrong_hash", "cut_off", "too_long", "http_404", "no_member", "does_not_run", "disk"]
)
def test_a_failure_keeps_the_old_copy(serve, old_copy, monkeypatch, broken):
    data = wheel("imageio_ffmpeg/other") if broken == "no_member" else wheel()
    build = serve(data)
    launched = []

    # Really starting the stand-in opens a "16-bit application" dialog on Windows.
    def refuse(*args, **_kwargs):
        launched.append(args)
        raise OSError(errno.ENOEXEC, "Exec format error")

    monkeypatch.setattr(installer.subprocess, "run", refuse)
    match broken:
        case "wrong_hash":
            build = replace(build, sha256="00" * 32)
        case "cut_off":
            build = replace(serve(data[:-1]), size=build.size, sha256=build.sha256)
        case "too_long":
            build = replace(build, size=build.size - 1)
        case "http_404":
            build = replace(build, url=build.url + ".gone")
        case "disk":

            def full(*_args):
                raise OSError(errno.ENOSPC, "No space left on device")

            monkeypatch.setattr(installer, "_extract", full)
    with pytest.raises(InstallError) as err:
        installer.install(build, progress=ignore)
    assert ("does not run on this system" in str(err.value)) == (broken == "does_not_run")
    assert len(launched) == (broken == "does_not_run")
    assert "\n" not in str(err.value)
    assert old_copy.read_bytes() == b"old ffmpeg"
    assert temporary_files() == []


def test_ctrl_c_leaves_nothing(serve):
    def interrupt(_progress):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        installer.install(serve(wheel()), progress=interrupt)
    assert temporary_files() == []
    assert not managed_path("ffmpeg").exists()


@pytest.mark.parametrize("action", ["install", "remove"])
def test_a_program_in_use(serve, runs, old_copy, monkeypatch, action):  # noqa: ARG001
    def busy(*_args, **_kwargs):
        raise PermissionError(errno.EACCES, "Access is denied")

    install = partial(installer.install, serve(wheel()), progress=ignore)
    run = install if action == "install" else partial(installer.remove, "ffmpeg")
    monkeypatch.setattr(Path, "replace", busy)
    monkeypatch.setattr(Path, "unlink", busy)
    with pytest.raises(InstallError, match="ffmpeg is in use; stop running conversions"):
        run()
    assert old_copy.read_bytes() == b"old ffmpeg"


def test_remove(serve, runs):  # noqa: ARG001
    installer.install(serve(wheel()), progress=ignore)
    assert installer.remove("ffmpeg") is True
    assert not managed_path("ffmpeg").parent.exists()
    assert installer.installed_version("ffmpeg") is None
    assert installer.remove("ffmpeg") is False


def test_version_of_a_copy_without_a_record(old_copy):  # noqa: ARG001
    assert installer.installed_version("ffmpeg") is None


@pytest.mark.parametrize(
    ("system", "machine", "libc", "key"),
    [
        ("win32", "win-amd64", "", "windows-x86_64"),
        ("win32", "win-arm64", "", "windows-aarch64"),
        ("win32", "win32", "", None),
        ("darwin", "arm64", "", "macos-aarch64"),
        ("darwin", "x86_64", "", "macos-x86_64"),
        ("linux", "x86_64", "2.28", "linux-x86_64"),
        ("linux", "aarch64", "2.41", "linux-aarch64"),
        ("linux", "x86_64", "2.27", None),
        ("linux", "x86_64", "", None),  # musl reports no version
        ("linux", "riscv64", "2.41", None),
        ("freebsd14", "amd64", "", None),
    ],
)
def test_build_for_this_system(monkeypatch, system, machine, libc, key):
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(sysconfig, "get_platform", lambda: machine)
    monkeypatch.setattr(platform, "machine", lambda: machine)
    monkeypatch.setattr(platform, "libc_ver", lambda: ("glibc" if libc else "", libc))
    assert installer.build_for_this_system("ffmpeg") == (None if key is None else FFMPEG[key])


def test_static_pandoc_on_linux(serve, runs, monkeypatch):
    import io
    import tarfile

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "machine", lambda: "aarch64")
    monkeypatch.setattr(platform, "libc_ver", lambda: ("", ""))
    build = installer.build_for_this_system("pandoc")
    assert build is not None
    assert build.url.endswith("-linux-arm64.tar.gz")
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        member = tarfile.TarInfo(f"pandoc-{build.version}/bin/pandoc")
        member.size = len(PROGRAM)
        archive.addfile(member, io.BytesIO(PROGRAM))
    local = replace(
        serve(data.getvalue(), "pandoc.tar.gz"), program="pandoc", version=build.version
    )
    path = installer.install(local, progress=ignore)
    assert path.read_bytes() == PROGRAM
    assert len(runs) == 1


def test_windows_arm_python_has_no_pandoc_build(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sysconfig, "get_platform", lambda: "win-arm64")
    assert installer.build_for_this_system("pandoc") is None
