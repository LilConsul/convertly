"""The Finder Quick Action: its two plists, and writing and removing it in a Services folder."""

import base64
import json
import logging
import plistlib
import shlex
import subprocess
import sys

import pytest

from convertly_cli.integrate import macos
from convertly_cli.integrate.macos import BUNDLE, IMAGE, INFO, RESOURCE, TITLE, WORKFLOW, MacMenu
from convertly_cli.integrate.menu import ICONS


@pytest.fixture
def program(tmp_path):
    return tmp_path / "Jane O'Neil $HOME" / "convertlyw"


@pytest.fixture
def refreshed():
    return []


@pytest.fixture
def mac(tmp_path, program, refreshed):
    return MacMenu(tmp_path / "Library" / "Services", program, pbs=lambda: refreshed.append(1))


def _plist(menu, name):
    return plistlib.loads(menu.entries()[name][""].encode())


def _action(menu):
    return _plist(menu, WORKFLOW)["actions"][0]["action"]


def _written(named):
    """The bytes a bundle file holds: text, or an image as base64."""
    if "base64" in named:
        return base64.b64decode(named["base64"])
    return named[""].encode()


def test_entries_are_the_two_plists_and_the_image(mac):
    assert set(mac.entries()) == {INFO, WORKFLOW, RESOURCE}


def test_the_image_is_the_template_png_of_the_package(mac):
    data = _written(mac.entries()[RESOURCE])
    assert data == (ICONS / "convertly-template.png").read_bytes()
    assert data.startswith(b"\x89PNG")
    # A name ending in "Template" makes macOS tint it for light and dark menus.
    assert f"Contents/Resources/{IMAGE}.png" == RESOURCE
    assert IMAGE.endswith("Template")


def test_info_plist_offers_the_action_in_finder_for_files(mac):
    (service,) = _plist(mac, INFO)["NSServices"]
    assert service == {
        "NSIconName": IMAGE,
        "NSMenuItem": {"default": TITLE},
        "NSMessage": "runWorkflowAsService",
        "NSRequiredContext": {"NSApplicationIdentifier": "com.apple.finder"},
        "NSSendFileTypes": ["public.data"],
    }


def test_the_workflow_runs_a_shell_script_with_the_files_as_arguments(mac, program):
    action = _action(mac)
    assert action["ActionBundlePath"] == "/System/Library/Automator/Run Shell Script.action"
    assert action["BundleIdentifier"] == "com.apple.RunShellScript"
    assert action["Class Name"] == "RunShellScriptAction"
    parameters = action["ActionParameters"]
    assert parameters["inputMethod"] == 1  # as arguments
    assert parameters["shell"] == "/bin/sh"
    assert parameters["COMMAND_STRING"] == f'exec {shlex.quote(str(program))} --choose "$@"'


def test_the_workflow_is_a_finder_quick_action_for_files(mac):
    meta = _plist(mac, WORKFLOW)["workflowMetaData"]
    assert meta["workflowTypeIdentifier"] == "com.apple.Automator.servicesMenu"
    assert meta["serviceApplicationBundleID"] == "com.apple.finder"
    assert meta["serviceInputTypeIdentifier"] == "com.apple.Automator.fileSystemObject"


def test_the_same_program_always_gives_the_same_bundle(mac, tmp_path, program):
    again = MacMenu(tmp_path / "elsewhere", program, pbs=lambda: None)
    assert mac.entries() == again.entries()


@pytest.mark.skipif(sys.platform == "win32", reason="runs the action's script with sh")
def test_the_script_quotes_the_program(mac, program):
    program.parent.mkdir()
    program.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -c "
        '"import json, sys; print(json.dumps(sys.argv[1:]))" "$@"\n',
        encoding="utf-8",
    )
    program.chmod(0o755)
    command = _action(mac)["ActionParameters"]["COMMAND_STRING"]
    done = subprocess.run(
        ["sh", "-c", command, "Run Shell Script", "a b.jpg", "-x'$y.png"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(done.stdout) == ["--choose", "a b.jpg", "-x'$y.png"]


def test_no_entries_without_converters(mac, monkeypatch):
    monkeypatch.setattr("convertly_cli.integrate.menu.build_menu", dict)
    assert mac.entries() == {}


def test_install_creates_the_services_folder(mac, refreshed):
    entries = mac.entries()
    mac.write(entries)
    assert mac.present()
    assert mac.bundle.name == BUNDLE
    for relative, named in entries.items():
        assert (mac.bundle / relative).read_bytes() == _written(named)
    assert refreshed == [1]


def test_write_replaces_an_edited_bundle(mac):
    mac.write(mac.entries())
    extra = mac.bundle / "Contents" / "Resources" / "x"
    extra.touch()
    (mac.bundle / WORKFLOW).write_text("edited", encoding="utf-8")
    mac.write(mac.entries())
    assert not extra.exists()
    assert (mac.bundle / WORKFLOW).read_text(encoding="utf-8") == mac.entries()[WORKFLOW][""]


def test_remove_deletes_the_whole_bundle(mac, refreshed):
    mac.write(mac.entries())
    assert mac.remove() == [str(mac.bundle)]
    assert not mac.present()
    assert mac.bundle.parent.is_dir()  # the Services folder is the user's
    assert mac.remove() == []
    assert refreshed == [1, 1, 1]


@pytest.mark.parametrize(
    "error", [OSError("no pbs"), subprocess.CalledProcessError(1, "pbs")], ids=["missing", "fails"]
)
def test_a_failing_pbs_is_logged_and_ignored(tmp_path, program, caplog, error):
    def pbs():
        raise error

    menu = MacMenu(tmp_path, program, pbs=pbs)
    with caplog.at_level(logging.DEBUG, logger=macos.__name__):
        menu.write(menu.entries())
        assert menu.remove() == [str(menu.bundle)]
    assert [r.message for r in caplog.records] == ["could not refresh the Services menu"] * 2
