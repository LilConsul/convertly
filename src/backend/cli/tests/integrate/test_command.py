"""`convertly integrate install` and `uninstall`, and the refresh at the end of every run."""

import json
import sys
from pathlib import Path

import pytest

from cli.tests.conftest import run, run_main
from convertly_cli import app
from convertly_cli.integrate import installed
from convertly_cli.integrate.macos import WORKFLOW, MacMenu
from convertly_cli.integrate.menu import build_menu
from convertly_core import install_hint

CONVERTERS = "convertly_core.converters"


@pytest.fixture
def program(monkeypatch, tmp_path):
    """`convertlyw.exe` where the command looks for it."""
    path = tmp_path / "Scripts" / "convertlyw.exe"
    path.parent.mkdir()
    path.touch()
    monkeypatch.setattr(installed, "program", lambda: path)
    return path


@pytest.fixture
def windows(monkeypatch, menu, program):
    """A system with a menu, in memory."""
    monkeypatch.setattr(installed, "current", lambda: menu)
    return program


@pytest.mark.usefixtures("windows")
def test_install_adds_the_menu_and_says_where_it_is(menu):
    r = run("integrate", "install")
    assert r.exit_code == 0, r.output
    first, second = r.stdout.splitlines()
    assert first == f'Added "Convert with Convertly" for {len(build_menu())} file types.'
    assert "Windows 11" in second
    assert "Show more options" in second
    assert menu.present()
    assert installed.record_path().is_file()


def test_install_prints_json(windows):
    r = run("integrate", "install", "--json")
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout) == {"extensions": sorted(build_menu()), "command": str(windows)}


@pytest.mark.usefixtures("windows")
def test_uninstall_says_what_it_removed(menu):
    run("integrate", "install")
    r = run("integrate", "uninstall")
    assert (r.exit_code, r.stdout) == (0, 'Removed "Convert with Convertly".\n')
    assert not menu.present()
    again = run("integrate", "uninstall")
    assert (again.exit_code, again.stdout) == (0, "Nothing to remove.\n")


@pytest.mark.usefixtures("windows")
def test_uninstall_prints_json():
    run("integrate", "install")
    removed = json.loads(run("integrate", "uninstall", "--json").stdout)
    assert removed == {"removed": ["jpg", str(installed.record_path())]}
    assert json.loads(run("integrate", "uninstall", "--json").stdout) == {"removed": []}


@pytest.fixture
def finder(monkeypatch, tmp_path):
    """macOS, with the Services folder and `convertlyw` in the test's folder."""
    program = tmp_path / "bin" / "convertlyw"
    program.parent.mkdir()
    program.touch()
    mac = MacMenu(tmp_path / "Services", program, pbs=lambda: None)
    monkeypatch.setattr(installed, "program", lambda: program)
    monkeypatch.setattr(installed, "current", lambda: mac)
    return mac


def test_install_on_macos_says_where_the_action_is(finder):
    r = run("integrate", "install")
    assert r.exit_code == 0, r.output
    assert r.stdout.splitlines() == [
        'Added "Convert with Convertly…" to Finder\'s Quick Actions.',
        "Right-click files, then Quick Actions > Convert with Convertly…",
        "If it is not listed, turn it on in Quick Actions > Customize…",
        "If it shows a blank icon, relaunch Finder: Option-right-click Finder in the Dock > Relaunch",
    ]
    assert finder.present()
    assert installed.record_path().is_file()


def test_install_json_on_macos(finder):
    r = run("integrate", "install", "--json")
    assert r.exit_code == 0, r.output
    command = str(installed.program())
    assert json.loads(r.stdout) == {"workflow": str(finder.bundle), "command": command}


def test_uninstall_on_macos_removes_the_action_and_the_record(finder):
    run("integrate", "install")
    r = run("integrate", "uninstall", "--json")
    assert json.loads(r.stdout) == {"removed": [str(finder.bundle), str(installed.record_path())]}
    assert not finder.present()
    assert not installed.record_path().exists()
    again = run("integrate", "uninstall")
    assert (again.exit_code, again.stdout) == (0, "Nothing to remove.\n")


def test_a_moved_program_gets_a_new_action_on_the_next_run(finder, tmp_path):
    run("integrate", "install")
    moved = MacMenu(finder.bundle.parent, tmp_path / "new" / "convertlyw", pbs=lambda: None)
    assert installed.refresh(lambda: moved)
    script = (finder.bundle / WORKFLOW).read_text(encoding="utf-8")
    assert str(tmp_path / "new" / "convertlyw") in script


@pytest.mark.parametrize("command", ["install", "uninstall"])
def test_other_systems_are_a_usage_error(monkeypatch, command):
    monkeypatch.setattr(installed, "current", lambda: None)
    r = run("integrate", command)
    assert r.exit_code == 2
    assert r.stderr == "Error: right-click integration supports only Windows and macOS for now\n"
    body = json.loads(run("integrate", command, "--json").stdout)
    assert body["error"]["code"] == "usage"


def test_install_without_the_windowless_program_says_how_to_get_it(windows, menu):
    windows.unlink()
    r = run("integrate", "install")
    assert r.exit_code == 5
    assert str(windows) in r.stderr
    assert "make install-cli" in r.stderr  # the tests run from a checkout
    assert not menu.present()


def test_the_repair_for_a_missing_program_fits_the_installer(windows, monkeypatch, tmp_path):
    windows.unlink()
    monkeypatch.setattr(install_hint, "editable_source", lambda _dist: None)
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    (tmp_path / "pipx_metadata.json").touch()
    r = run("integrate", "install")
    assert r.exit_code == 5
    assert "pipx reinstall convertly-cli" in r.stderr
    assert "'convertly integrate install'" in r.stderr
    assert "make" not in r.stderr


@pytest.mark.usefixtures("windows")
def test_install_without_any_conversion_points_to_doctor(menu):
    menu.planned = {}
    r = run("integrate", "install")
    assert r.exit_code == 5
    [error] = r.stderr.splitlines()
    assert error.startswith("Error: ")
    assert "convertly doctor" in error
    assert menu.writes == 0
    assert not installed.record_path().exists()
    body = json.loads(run("integrate", "install", "--json").stdout)
    assert body["error"]["code"] == "missing_tool"


@pytest.mark.usefixtures("windows")
def test_uninstall_during_a_conversion_says_which_file_stays(menu, in_use):
    run("integrate", "install")
    log = installed.log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    log.touch()
    in_use.add(log.name)
    r = run("integrate", "uninstall")
    assert r.exit_code == 0
    assert r.stdout == 'Removed "Convert with Convertly".\n'
    assert r.stderr == f"{log} stays: a conversion is using it.\n"
    assert not menu.present()
    again = run("integrate", "uninstall")
    assert (again.exit_code, again.stdout) == (0, "Nothing to remove.\n")
    assert str(log) in again.stderr


@pytest.mark.usefixtures("windows")
def test_uninstall_during_a_conversion_prints_only_json(in_use):
    run("integrate", "install")
    log = installed.log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    log.touch()
    in_use.add(log.name)
    r = run("integrate", "uninstall", "--json")
    assert r.exit_code == 0
    assert json.loads(r.output) == {"removed": ["jpg", str(installed.record_path())]}


@pytest.mark.usefixtures("windows")
def test_uninstall_fails_when_the_record_cannot_be_deleted(menu, in_use):
    run("integrate", "install")
    in_use.add(installed.record_path().name)
    r = run("integrate", "uninstall")
    assert r.exit_code == 3
    assert str(installed.record_path()) in r.stderr
    assert menu.present()


def test_uninstall_needs_no_windowless_program(windows):
    run("integrate", "install")
    windows.unlink()
    assert run("integrate", "uninstall").exit_code == 0


@pytest.mark.usefixtures("windows")
@pytest.mark.parametrize("command", ["install", "uninstall"])
def test_a_registry_error_is_one_line(menu, command):
    menu.error = PermissionError(13, "Access is denied")
    r = run("integrate", command)
    assert r.exit_code == 3
    assert r.stderr == "Error: cannot change the right-click menu: Access is denied\n"


@pytest.mark.usefixtures("windows")
def test_a_file_error_names_the_file():
    folder = installed.record_path().parent
    folder.parent.mkdir(parents=True, exist_ok=True)
    folder.write_text("a file where the folder should be", encoding="utf-8")
    r = run("integrate", "install")
    assert r.exit_code == 3
    assert r.stderr.startswith(f"Error: cannot change {folder}")
    assert len(r.stderr.splitlines()) == 1


@pytest.mark.usefixtures("windows")
def test_a_record_that_cannot_be_replaced_is_named_itself(monkeypatch):
    def refuse(self, target):
        raise PermissionError(13, "Access is denied", str(self), None, str(target))

    monkeypatch.setattr(Path, "replace", refuse)
    r = run("integrate", "install")
    assert r.exit_code == 3
    assert r.stderr == f"Error: cannot change {installed.record_path()}: Access is denied\n"


# --- The refresh at the end of a run -------------------------------------------------------------


@pytest.fixture
def refreshes(monkeypatch):
    """How often a run asked for a refresh of the menu."""
    calls = []
    monkeypatch.setattr(installed, "refresh", lambda: calls.append(1))
    return calls


def test_a_run_that_loaded_the_converters_refreshes_the_menu(refreshes):
    assert run_main("formats").exit_code == 0
    assert refreshes == [1]


def test_a_run_without_converters_does_not(refreshes, monkeypatch):
    monkeypatch.delitem(app.sys.modules, CONVERTERS, raising=False)
    assert run_main("version").exit_code == 0
    assert refreshes == []


@pytest.mark.parametrize("args", [["formats"], ["formats", "--json"], ["formats", "nonsense"]])
def test_a_refresh_that_raises_changes_nothing(monkeypatch, args):
    expected = run_main(*args)

    def broken():
        raise RuntimeError("bug")

    monkeypatch.setattr(installed, "refresh", broken)
    assert run_main(*args) == expected


def test_after_run_goes_on_after_an_error(refreshes, monkeypatch):
    def broken(_root):
        raise RuntimeError("bug")

    monkeypatch.setattr(app.catalog, "refresh", broken)
    run("formats")  # loads the converters
    app.after_run()
    assert refreshes == [1]


@pytest.mark.usefixtures("refreshes")
@pytest.mark.parametrize("step", ["catalog", "menu"])
def test_ctrl_c_while_refreshing_keeps_the_result(monkeypatch, step):
    args = ["formats", "nonsense"]
    run("formats")  # loads the converters
    expected = run_main(*args)
    assert expected.exit_code == 2

    def interrupted(*_args):
        raise KeyboardInterrupt

    monkeypatch.setattr(app.catalog if step == "catalog" else installed, "refresh", interrupted)
    assert run_main(*args) == expected
