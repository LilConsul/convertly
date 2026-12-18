import plistlib
import shlex
import subprocess
import sys

import pytest

from convertly_cli.integrate.macos import TITLE, MacMenu


@pytest.fixture
def mac(tmp_path):
    calls = []
    menu = MacMenu(
        tmp_path / "Library" / "Services",
        tmp_path / "Jane O'Neil" / "convertlyw",
        pbs=lambda: calls.append(True),
    )
    return menu, calls


def test_entries_are_the_two_plists(mac):
    menu, _ = mac
    entries = menu.entries()
    assert set(entries) == {"Contents/Info.plist", "Contents/document.wflow"}
    assert all(plistlib.loads(text[""].encode()) for text in entries.values())


def test_info_plist_offers_the_action_in_finder(mac):
    menu, _ = mac
    info = plistlib.loads(menu.entries()["Contents/Info.plist"][""].encode())
    service = info["NSServices"][0]
    assert service["NSMenuItem"]["default"] == TITLE
    assert service["NSMessage"] == "runWorkflowAsService"
    assert service["NSRequiredContext"]["NSApplicationIdentifier"] == "com.apple.finder"
    assert service["NSSendFileTypes"] == ["public.data"]


@pytest.mark.skipif(sys.platform == "win32", reason="the macOS shell script")
def test_the_script_quotes_the_program(mac, tmp_path):
    menu, _ = mac
    program = tmp_path / "Jane O'Neil" / "convertlyw"
    program.parent.mkdir()
    program.write_text(
        "#!/bin/sh\npython3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' \"$@\"\n",
        encoding="utf-8",
    )
    program.chmod(0o755)
    entries = menu.entries()
    script = entries["Contents/document.wflow"][""]
    workflow = plistlib.loads(script.encode())
    action = workflow["actions"][0]["action"]["ActionParameters"]
    assert action["COMMAND_STRING"] == f'exec {shlex.quote(str(program))} --choose "$@"'
    done = subprocess.run(
        ["sh", "-c", action["COMMAND_STRING"], "convertlyw", "a b.jpg", "-x.png"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert '"--choose"' not in done.stdout


def test_install_creates_and_replaces_the_bundle(mac):
    menu, calls = mac
    menu.write(menu.entries())
    assert menu.present()
    assert calls == [True]
    (menu.bundle / "Contents" / "Resources").mkdir(parents=True)
    (menu.bundle / "Contents" / "Resources" / "x").touch()
    (menu.bundle / "Contents" / "document.wflow").write_text("edited", encoding="utf-8")
    menu.write(menu.entries())
    assert not (menu.bundle / "Contents" / "Resources").exists()
    assert b"<plist" in (menu.bundle / "Contents" / "document.wflow").read_bytes()


def test_remove_deletes_the_bundle_and_is_repeatable(mac):
    menu, calls = mac
    menu.write(menu.entries())
    assert menu.remove() == [str(menu.bundle)]
    assert not menu.bundle.exists()
    assert menu.remove() == []
    assert calls == [True, True, True]
