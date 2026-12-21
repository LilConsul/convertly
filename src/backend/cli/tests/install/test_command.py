import json

import pytest

from cli.tests.conftest import run_main
from cli.tests.install.conftest import wheel
from convertly_cli import app
from convertly_cli.install import installer
from convertly_cli.install.installer import InstallError
from convertly_core.framework.programs import managed_path

pytestmark = pytest.mark.usefixtures("empty_path", "runs")


@pytest.fixture
def build(serve, monkeypatch):
    made = serve(wheel())
    monkeypatch.setattr(installer, "build_for_this_system", lambda _: made)
    return made


@pytest.fixture
def on_path(empty_path):
    path = empty_path / managed_path("ffmpeg").name
    path.write_bytes(b"system ffmpeg")
    path.chmod(0o755)
    return path


def test_list(build):  # noqa: ARG001
    assert "ffmpeg  not installed" in run_main("install").stdout
    run_main("install", "ffmpeg")
    assert f"ffmpeg  installed 9.0.2: {managed_path('ffmpeg')}" in run_main("install").stdout


def test_list_names_the_one_on_path(on_path):
    out = run_main("install").stdout.lower()
    assert f"ffmpeg  on path: {on_path}".lower() in out


def test_install(build):  # noqa: ARG001
    r = run_main("install", "ffmpeg")
    assert (r.exit_code, r.stdout) == (0, "ffmpeg 9.0.2 installed\n")
    assert managed_path("ffmpeg").exists()


def test_already_on_path(build, on_path):  # noqa: ARG001
    r = run_main("install", "ffmpeg")
    assert r.exit_code == 0
    assert "ffmpeg is already on PATH" in r.stdout
    assert not managed_path("ffmpeg").exists()


def test_force_says_path_still_comes_first(build, on_path):  # noqa: ARG001
    r = run_main("install", "ffmpeg", "--force")
    assert r.exit_code == 0
    assert "the one on PATH still comes first" in r.stderr
    assert managed_path("ffmpeg").exists()


def test_already_installed(build):  # noqa: ARG001
    run_main("install", "ffmpeg")
    r = run_main("install", "ffmpeg")
    assert (r.exit_code, r.stdout) == (0, "ffmpeg 9.0.2 is already installed\n")


def test_another_version_is_replaced(build):  # noqa: ARG001
    path = managed_path("ffmpeg")
    path.parent.mkdir(parents=True)
    path.write_bytes(b"old")
    path.chmod(0o755)
    assert run_main("install", "ffmpeg").stdout == "ffmpeg 9.0.2 installed\n"
    assert path.read_bytes() != b"old"


def test_uninstall(build):  # noqa: ARG001
    run_main("install", "ffmpeg")
    r = run_main("uninstall", "ffmpeg")
    assert (r.exit_code, r.stdout) == (0, "ffmpeg uninstalled\n")
    assert not managed_path("ffmpeg").exists()
    r = run_main("uninstall", "ffmpeg")
    assert (r.exit_code, r.stdout) == (0, "nothing to uninstall\n")


def test_uninstall_leaves_the_one_on_path(build, on_path):  # noqa: ARG001
    run_main("install", "ffmpeg", "--force")
    r = run_main("uninstall", "ffmpeg")
    assert (r.exit_code, r.stdout) == (0, "ffmpeg uninstalled\n")
    assert on_path.exists()


def test_uninstall_json(build):  # noqa: ARG001
    run_main("install", "ffmpeg")
    body = {"program": "ffmpeg", "version": None, "path": None, "changed": True}
    assert json.loads(run_main("uninstall", "ffmpeg", "--json").stdout) == body
    again = json.loads(run_main("uninstall", "ffmpeg", "--json").stdout)
    assert again == body | {"changed": False}


def test_uninstall_error(build, monkeypatch):  # noqa: ARG001
    def in_use(_name):
        raise InstallError("ffmpeg is in use; stop running conversions and try again")

    monkeypatch.setattr(installer, "remove", in_use)
    r = run_main("uninstall", "ffmpeg")
    assert (r.exit_code, r.stdout) == (5, "")
    assert "ffmpeg is in use" in r.stderr


@pytest.mark.parametrize(
    "args",
    [
        ["install", "--force"],
        ["install", "unknown"],
        ["uninstall"],
        ["uninstall", "unknown"],
    ],
)
def test_usage_errors(args):
    r = run_main(*args)
    assert r.exit_code == 2
    assert "ffmpeg" in r.stderr


def test_json(build):  # noqa: ARG001
    body = json.loads(run_main("install", "ffmpeg", "--json").stdout)
    assert body == {
        "program": "ffmpeg",
        "version": "9.0.2",
        "path": str(managed_path("ffmpeg")),
        "changed": True,
    }
    assert json.loads(run_main("install", "ffmpeg", "--json").stdout)["changed"] is False
    listed = json.loads(run_main("install", "--json").stdout)
    assert listed == {
        "programs": [
            {
                "program": "ffmpeg",
                "version": "9.0.2",
                "path": str(managed_path("ffmpeg")),
                "origin": "managed",
            },
            {"program": "pandoc", "version": None, "path": None, "origin": None},
        ]
    }


@pytest.mark.parametrize(
    ("os_name", "hint"),
    [
        ("windows", "winget install ffmpeg"),
        ("macos", "brew install ffmpeg"),
        ("linux", "package manager"),
    ],
)
def test_no_build_for_this_system(monkeypatch, os_name, hint):
    monkeypatch.setattr(installer, "build_for_this_system", lambda _: None)
    monkeypatch.setattr(installer, "current_os", lambda: os_name)
    r = run_main("install", "ffmpeg")
    assert r.exit_code == 5
    assert hint in r.stderr


def test_failed_download(build, monkeypatch):
    from dataclasses import replace

    broken = replace(build, sha256="00" * 32)
    monkeypatch.setattr(installer, "build_for_this_system", lambda _: broken)
    r = run_main("install", "ffmpeg")
    assert r.exit_code == 5
    assert "does not match" in r.stderr
    assert "Traceback" not in r.stderr


def test_broken_setting_is_reported(tmp_path, monkeypatch):
    from convertly_core.core_settings import CoreSettings
    from convertly_core.framework import programs

    monkeypatch.setattr(programs, "core_settings", CoreSettings(ffmpeg_path=tmp_path / "gone"))
    r = run_main("install")
    assert r.exit_code == 0
    assert "CONVERTLY_FFMPEG_PATH points to" in r.stdout


@pytest.fixture
def refreshes(monkeypatch):
    """What a run refreshed at its end, when no earlier run loaded the converters."""
    calls = []
    monkeypatch.setattr(app.catalog, "refresh", lambda _root: calls.append("completion"))
    monkeypatch.setattr(app.installed, "refresh", lambda: calls.append("menu"))

    def run(*args):
        calls.clear()
        monkeypatch.delitem(app.sys.modules, app._CONVERTERS, raising=False)
        assert run_main(*args).exit_code == 0
        return list(calls)

    return run


def test_a_change_refreshes_completion_and_the_menu(build, refreshes):  # noqa: ARG001
    assert refreshes("install", "ffmpeg") == ["completion", "menu"]
    assert refreshes("install", "ffmpeg") == []  # nothing changed
    assert refreshes("uninstall", "ffmpeg") == ["completion", "menu"]
    assert refreshes("install") == []


def test_pandoc_install_and_uninstall(serve, monkeypatch, runs):
    from dataclasses import replace

    from convertly_core.framework.requirements import Program

    target = managed_path("pandoc")
    package = wheel(f"pandoc-3.15/bin/{target.name}")
    build = replace(serve(package, "pandoc.zip"), program="pandoc", version="3.15")
    monkeypatch.setattr(installer, "build_for_this_system", lambda _: build)
    monkeypatch.setattr(Program, "_version", lambda *_: "3.15")
    assert run_main("install", "pandoc").stdout == "pandoc 3.15 installed\n"
    assert target.is_file()
    assert "pandoc  installed 3.15" in run_main("install").stdout
    assert "already installed" in run_main("install", "pandoc").stdout
    assert len(runs) == 1
    assert run_main("uninstall", "pandoc").stdout == "pandoc uninstalled\n"
    assert not target.exists()


@pytest.mark.parametrize(
    ("system", "hint"),
    [
        ("windows", "winget install --id JohnMacFarlane.Pandoc"),
        ("macos", "brew install pandoc"),
        ("linux", "package manager"),
    ],
)
def test_no_pandoc_build(monkeypatch, system, hint):
    monkeypatch.setattr(installer, "build_for_this_system", lambda _: None)
    monkeypatch.setattr(installer, "current_os", lambda: system)
    result = run_main("install", "pandoc")
    assert result.exit_code == 5
    assert hint in result.stderr
