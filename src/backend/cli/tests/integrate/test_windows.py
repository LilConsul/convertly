"""The menu as registry values, against an in-memory registry (and the real one on Windows)."""

import sys
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from convertly_cli.common import notify
from convertly_cli.integrate.menu import ICONS
from convertly_cli.integrate.windows import WindowsMenu

if TYPE_CHECKING:
    from cli.tests.integrate.conftest import MemoryRegistry

PROGRAM = Path(r"C:\x y\convertlyw.exe")
BASE = r"SystemFileAssociations\.jpg\shell\Convertly"


def menu(registry: MemoryRegistry) -> WindowsMenu:
    return WindowsMenu(registry, PROGRAM)


@pytest.fixture
def jpeg_menu(registry, make_converter, isolated_registry):  # noqa: ARG001 - start with an empty registry
    from convertly_core.framework import registry as converters

    converters.register(make_converter("test_image", {"jpg"}, {"bmp", "gif", "png"}))
    return menu(registry)


def test_entries_use_the_submenu_form_that_works_on_windows_11(jpeg_menu):
    values = jpeg_menu.entries()
    assert values[BASE] == {
        "Icon": str(ICONS / "convertly.ico"),
        "MUIVerb": "Convert with Convertly",
        "MultiSelectModel": "Player",
        "SubCommands": "",
    }
    shell = BASE + r"\shell"
    assert values[shell + r"\03png"] == {"MUIVerb": "PNG", "MultiSelectModel": "Player"}
    assert values[shell + r"\03png\command"] == {"": r'"C:\x y\convertlyw.exe" png "%1"'}
    assert values[shell + r"\99other\command"] == {"": r'"C:\x y\convertlyw.exe" --pick "%1"'}
    assert values[r"AppUserModelId\Convertly"] == {"DisplayName": "Convertly"}


def test_the_icon_is_an_ico_file_of_the_package(registry):
    icon = Path(menu(registry).entries()[BASE]["Icon"])
    assert icon.is_file()
    assert icon.read_bytes()[:4] == b"\x00\x00\x01\x00"  # the ICO header


def test_notifications_look_for_the_app_id_the_menu_registers(registry):
    keys = [rf"Software\Classes\{key}" for key in menu(registry).entries()]
    assert notify._REGISTERED_KEY in keys
    assert notify._REGISTERED_KEY.endswith(rf"\{notify.APP_ID}")


@pytest.mark.usefixtures("isolated_registry")
def test_without_converters_there_are_no_entries(registry):
    assert menu(registry).entries() == {}


def test_writing_twice_leaves_the_same_state(registry):
    m = menu(registry)
    m.write(m.entries())
    first = registry.snapshot()
    m.write(m.entries())
    assert registry.snapshot() == first
    assert m.present()
    assert first[BASE]["SubCommands"] == ""


def test_a_smaller_menu_deletes_the_stale_keys_and_values(registry, jpeg_menu):
    m = jpeg_menu
    values = m.entries()
    m.write(values)
    smaller = {k: dict(v) for k, v in values.items() if not k.startswith(BASE + r"\shell\03png")}
    smaller[BASE]["Icon"] = "x"
    m.write(smaller)
    state = registry.snapshot()
    assert BASE + r"\shell\03png" not in state
    assert BASE + r"\shell\03png\command" not in state
    assert BASE + r"\shell\02gif" in state
    registry.set_value(BASE, "Stale", "1")
    m.write(smaller)
    assert "Stale" not in registry.snapshot()[BASE]


def test_an_extension_the_menu_no_longer_has_is_removed(registry):
    registry.set_value(r"SystemFileAssociations\.old\shell\Convertly", "MUIVerb", "x")
    registry.set_value(r"SystemFileAssociations\.old\shell\Convertly\shell\01a\command", "", "x")
    m = menu(registry)
    m.write(m.entries())
    assert not registry.exists(r"SystemFileAssociations\.old")


def test_new_values_are_set_before_anything_is_deleted(registry):
    registry.set_value(r"SystemFileAssociations\.old\shell\Convertly", "MUIVerb", "x")
    registry.fail_delete = True
    m = menu(registry)
    with pytest.raises(OSError, match="access denied"):
        m.write(m.entries())
    assert registry.snapshot()[BASE]["MUIVerb"] == "Convert with Convertly"
    assert m.present()


def test_remove_restores_the_starting_state(registry):
    registry.set_value(r"SystemFileAssociations\.jpg\shell\Other", "MUIVerb", "theirs")
    registry.set_value(r"SystemFileAssociations\.png", "PerceivedType", "image")
    registry.set_value(r"SystemFileAssociations\.empty\x", "a", "b")
    registry.delete_value(r"SystemFileAssociations\.empty\x", "a")
    registry.set_value(r"AppUserModelId\Theirs", "DisplayName", "T")
    start = registry.snapshot()
    m = menu(registry)
    m.write(m.entries())
    registry.set_value(r"SystemFileAssociations\.old\shell\Convertly", "MUIVerb", "x")
    removed = m.remove()
    assert registry.snapshot() == start
    assert BASE in removed
    assert r"SystemFileAssociations\.old\shell\Convertly" in removed
    assert not m.present()


def test_remove_prunes_what_it_emptied_but_never_the_root(registry):
    m = menu(registry)
    m.write(m.entries())
    m.remove()
    assert registry.snapshot() == {}
    assert m.remove() == []


def test_the_app_id_alone_is_no_menu(registry):
    m = menu(registry)
    registry.set_value(r"AppUserModelId\Convertly", "DisplayName", "Convertly")
    registry.set_value(r"SystemFileAssociations\.jpg\shell\Other", "MUIVerb", "theirs")
    assert not m.present()  # a refresh must not bring back a menu deleted by hand
    assert m.remove() == [r"AppUserModelId\Convertly", "AppUserModelId"]


def test_keys_and_values_compare_without_case(registry):
    m = menu(registry)
    values = m.entries()
    shouting = r"SystemFileAssociations\.JPG\SHELL\CONVERTLY"
    registry.set_value(shouting + r"\shell\03PNG\command", "", "stale")
    registry.set_value(shouting + r"\shell\03PNG", "MUIVerb", "stale")
    registry.set_value(shouting, "muiverb", "stale")
    registry.set_value(shouting, "ICON", "stale")
    registry.set_value(shouting, "Position", "stale")
    smaller = {k: v for k, v in values.items() if "03png" not in k}
    m.write(smaller)
    state = registry.snapshot()
    assert not any("03png" in key.casefold() for key in state)  # the stale key, whatever its case
    assert state[shouting] == {
        "ICON": str(ICONS / "convertly.ico"),
        "muiverb": "Convert with Convertly",  # one value, not two; Windows keeps the first spelling
        "MultiSelectModel": "Player",
        "SubCommands": "",
    }
    m.remove()
    assert registry.snapshot() == {}


def test_a_value_set_over_another_spelling_overwrites_it(registry):
    registry.set_value("K", "MUIVerb", "a")
    registry.set_value("K", "muiverb", "b")
    assert registry.snapshot() == {"K": {"MUIVerb": "b"}}


def test_changed_tells_explorer(registry):
    m = menu(registry)
    m.write(m.entries())
    m.remove()
    assert registry.notified == 2


if sys.platform == "win32":
    import winreg

    from convertly_cli.integrate.windows import WinRegistry

    @pytest.fixture
    def real():
        root = rf"Software\ConvertlyTest-{uuid4()}"
        yield WinRegistry(root)
        _delete_tree(root)

    def _delete_tree(key: str) -> None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                names = [winreg.EnumKey(handle, i) for i in range(winreg.QueryInfoKey(handle)[0])]
        except FileNotFoundError:
            return
        for name in names:
            _delete_tree(rf"{key}\{name}")
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)

    def test_the_real_registry_writes_rewrites_and_removes(real):
        m = WindowsMenu(real, PROGRAM)
        real.set_value(r"SystemFileAssociations\.jpg\shell\Other", "MUIVerb", "theirs")
        m.write(m.entries())
        m.write(m.entries())
        assert m.present()
        assert real.has_values(BASE)
        assert sorted(real.values(BASE)) == ["Icon", "MUIVerb", "MultiSelectModel", "SubCommands"]
        smaller = {k: v for k, v in m.entries().items() if "03png" not in k}
        m.write(smaller)
        assert not real.exists(BASE + r"\shell\03png")
        assert real.exists(BASE + r"\shell\02gif")
        m.remove()
        assert not m.present()
        assert real.exists(r"SystemFileAssociations\.jpg\shell\Other")
        assert not real.exists(r"SystemFileAssociations\.png")

    def test_the_real_registry_answers_for_a_missing_key(real):
        assert not real.exists("Nope")
        assert real.subkeys("Nope") == []
        assert not real.has_values("Nope")
