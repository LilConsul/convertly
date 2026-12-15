"""The record of the installed menu, and what a later run does with it."""

import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest

from convertly_cli.completion.cache import cache_dir
from convertly_cli.integrate import installed, windows
from convertly_cli.integrate.menu import Entry

NEW_LABEL = {"jpg": {"01png": "Png image"}}
NEW_TARGET = {"jpg": {"01png": "PNG", "02webp": "WebP"}}


def _record():
    return json.loads(installed.record_path().read_text(encoding="utf-8"))


def _change_record(**changes):
    installed.record_path().write_text(json.dumps(_record() | changes), encoding="utf-8")


def _refresh(menu):
    return installed.refresh(lambda: menu)


def test_the_record_is_in_the_tests_own_folder(tmp_path):
    assert installed.record_path().is_relative_to(tmp_path)
    assert installed.record_path().name == "right-click.json"


def test_install_writes_the_menu_and_the_record(menu):
    installed.install(menu)
    assert menu.menu == menu.planned
    assert _record() == {"schema": 1, "environment": sys.prefix, "entries": menu.planned}
    assert list(installed.record_path().parent.iterdir()) == [installed.record_path()]


def test_the_record_is_written_after_the_menu(menu):
    menu.error = OSError("access denied")
    with pytest.raises(OSError, match="access denied"):
        installed.install(menu)
    assert not installed.record_path().exists()


def test_a_record_that_cannot_be_replaced_stays_whole(menu, monkeypatch):
    installed.install(menu)
    before = installed.record_path().read_bytes()

    def refuse(self, target):
        raise PermissionError(f"in use: {self} -> {target}")

    monkeypatch.setattr(Path, "replace", refuse)
    menu.planned = NEW_TARGET
    with pytest.raises(PermissionError):
        installed.install(menu)
    assert installed.record_path().read_bytes() == before
    assert list(installed.record_path().parent.iterdir()) == [installed.record_path()]


@pytest.mark.parametrize("planned", [NEW_LABEL, NEW_TARGET], ids=["label", "target"])
def test_refresh_writes_a_changed_menu(menu, planned):
    installed.install(menu)
    menu.planned = planned
    assert _refresh(menu) is True
    assert menu.menu == planned
    assert _record()["entries"] == planned
    assert _refresh(menu) is False


def test_refresh_leaves_an_unchanged_menu_alone(menu):
    installed.install(menu)
    assert _refresh(menu) is False
    assert menu.writes == 1


def _never():
    raise AssertionError("the menu was asked for")


def test_refresh_without_a_record_asks_for_no_menu(monkeypatch):
    monkeypatch.setattr(installed.logger, "debug", _never)  # refresh logs whatever it catches
    assert installed.refresh(_never) is False


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b'{"schema": 1, "envi',
        b"[]",
        b"\xff\xfe\x00",
        b"[" * 100_000,
        json.dumps({"schema": 2, "environment": sys.prefix, "entries": {}}).encode(),
        json.dumps({"environment": sys.prefix, "entries": {}}).encode(),
    ],
    ids=["empty", "half", "list", "binary", "nested", "other schema", "no schema"],
)
def test_a_broken_record_is_ignored_and_can_be_replaced_or_removed(menu, content):
    path = installed.record_path()
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    menu.menu = {"old": {}}
    assert _refresh(menu) is False
    assert menu.writes == 0
    assert path.read_bytes() == content
    installed.install(menu)
    assert _record()["entries"] == menu.planned
    path.write_bytes(content)
    assert str(path) in installed.uninstall(menu)
    assert not path.exists()
    assert menu.menu is None


def test_refresh_leaves_another_environments_menu_alone(menu):
    installed.install(menu)
    _change_record(environment="/another/venv")
    menu.planned = NEW_TARGET
    assert installed.refresh(_never) is False
    assert _refresh(menu) is False
    assert menu.writes == 1


def test_install_takes_over_another_environments_menu(menu):
    installed.install(menu)
    _change_record(environment="/another/venv")
    menu.planned = NEW_TARGET
    installed.install(menu)
    assert menu.menu == NEW_TARGET
    assert _record()["environment"] == sys.prefix


def test_refresh_never_brings_back_a_removed_menu(menu):
    installed.install(menu)
    menu.menu = None  # removed by hand: the record is still there
    menu.planned = NEW_TARGET
    assert _refresh(menu) is False
    assert menu.menu is None


def test_refresh_does_nothing_after_uninstall(menu):
    installed.install(menu)
    installed.uninstall(menu)
    menu.planned = NEW_TARGET
    assert _refresh(menu) is False
    assert menu.menu is None


def test_refresh_does_nothing_where_there_is_no_integration(menu):
    installed.install(menu)
    assert installed.refresh(lambda: None) is False


@pytest.mark.parametrize("error", [OSError("access denied"), RuntimeError("bug")])
def test_a_failed_refresh_is_logged_and_tried_again(menu, caplog, error):
    installed.install(menu)
    before = installed.record_path().read_bytes()
    menu.planned = NEW_TARGET
    menu.error = error
    with caplog.at_level(logging.DEBUG, logger="convertly_cli"):
        assert _refresh(menu) is False
    assert [record.levelno for record in caplog.records] == [logging.DEBUG]
    assert str(error) in caplog.text
    assert installed.record_path().read_bytes() == before
    menu.error = None
    assert _refresh(menu) is True
    assert menu.menu == NEW_TARGET


def test_a_menu_outlives_a_time_without_converters(registry, monkeypatch):
    windows_menu = windows.WindowsMenu(registry, Path("convertlyw.exe"))
    installed.install(windows_menu)
    menu_before, record_before = registry.snapshot(), installed.record_path().read_bytes()
    with monkeypatch.context() as missing:
        missing.setattr(windows, "build_menu", dict)
        assert _refresh(windows_menu) is False
    assert registry.snapshot() == menu_before
    assert installed.record_path().read_bytes() == record_before
    monkeypatch.setattr(windows, "build_menu", lambda: {".new": (Entry("png", "PNG"),)})
    assert _refresh(windows_menu) is True
    assert registry.subkeys("SystemFileAssociations") == [".new"]
    assert _record()["entries"] == windows_menu.entries()


def test_uninstall_removes_the_menu_and_every_file_of_ours(menu):
    installed.install(menu)
    clicks = cache_dir() / "clicks"
    (clicks / "png").mkdir(parents=True)
    (clicks / "png" / "lock").touch()
    log = cache_dir() / "right-click.log"
    log.write_text("x", encoding="utf-8")
    removed = installed.uninstall(menu)
    assert sorted(removed) == sorted(["jpg", str(installed.record_path()), str(clicks), str(log)])
    assert not cache_dir().exists()
    assert not installed.record_path().parent.exists()
    assert installed.uninstall(menu) == []


def test_uninstall_keeps_other_files(menu):
    installed.install(menu)
    script = installed.record_path().with_name("completion.bash")
    catalog = cache_dir() / "completion-1-abc.json"
    catalog.parent.mkdir(parents=True, exist_ok=True)
    for file in (script, catalog):
        file.touch()
    installed.uninstall(menu)
    assert script.exists()
    assert catalog.exists()


def test_uninstall_removes_a_menu_without_a_record(menu):
    menu.menu = {"old": {}}
    assert installed.uninstall(menu) == ["old"]
    assert menu.menu is None


def test_a_failed_uninstall_can_be_repeated(menu):
    installed.install(menu)
    menu.error = OSError("access denied")
    with pytest.raises(OSError, match="access denied"):
        installed.uninstall(menu)
    menu.error = None
    menu.planned = NEW_TARGET
    assert _refresh(menu) is False  # whoever asked to remove it never gets it back
    assert "jpg" in installed.uninstall(menu)


def test_current_is_none_off_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert installed.current() is None


def test_the_program_is_in_the_environments_scripts_folder():
    assert installed.program().name == "convertlyw.exe"
    assert installed.program().parent in (Path(sys.prefix) / "Scripts", Path(sys.prefix) / "bin")


if sys.platform == "win32":

    def test_current_writes_commands_for_this_environment(monkeypatch, registry):
        monkeypatch.setattr(windows, "WinRegistry", lambda: registry)
        found = installed.current()
        assert found is not None
        installed.install(found)
        base = r"SystemFileAssociations\.jpg\shell\Convertly\shell\99other\command"
        assert registry.snapshot()[base] == {"": f'"{installed.program()}" --pick "%1"'}


@pytest.mark.slow
def test_without_a_record_a_refresh_imports_no_menu_code():
    code = (
        "import sys; from convertly_cli.integrate import installed; installed.refresh(); "
        "print(*sys.modules)"
    )
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    loaded = set(run.stdout.split())
    assert "convertly_cli.integrate.installed" in loaded
    assert not loaded & {"convertly_cli.integrate.menu", "convertly_cli.integrate.windows"}
