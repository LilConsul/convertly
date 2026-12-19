"""The menu as one Finder Quick Action in `~/Library/Services`; nothing needs admin rights.

The bundle holds two plists and an image: `Info.plist` tells macOS which files the action is for
and names the image, and `document.wflow` is an Automator workflow with one "Run Shell Script"
action. Its script only starts `convertlyw --choose` with the selected files as arguments, so the
logic stays in Python. The image goes where Automator puts a custom one, `Contents/Resources`;
its name ends in "Template", so macOS tints it for light and dark menus.

The workflow follows what Automator saves for a Quick Action that receives "files or folders" in
Finder and runs a shell script with input "as arguments". The UUIDs are fixed, so the same program
always gives the same bundle and a refresh has nothing to rewrite.
"""

import base64
import logging
import plistlib
import shlex
import shutil
import subprocess
from typing import TYPE_CHECKING

from convertly_cli.integrate.menu import ICONS
from convertly_cli.integrate.windowless import CHOOSE

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from convertly_cli.integrate.installed import Values

logger = logging.getLogger(__name__)

TITLE = "Convert with Convertly…"
BUNDLE = "Convert with Convertly.workflow"
INFO = "Contents/Info.plist"
WORKFLOW = "Contents/document.wflow"
IMAGE = "workflowCustomImageTemplate"
RESOURCE = f"Contents/Resources/{IMAGE}.png"
_IMAGE_FILE = ICONS / "convertly-template.png"

_FINDER = "com.apple.finder"
_FINDER_PATH = "/System/Library/CoreServices/Finder.app"
_FILES = "com.apple.Automator.fileSystemObject"
_NOTHING = "com.apple.Automator.nothing"
_ACTION = "/System/Library/Automator/Run Shell Script.action"
_ACTION_VERSION = "2.0.3"
_AS_ARGUMENTS = 1
_STRINGS = {"Container": "List", "Types": ["com.apple.cocoa.string"]}
_PBS = "/System/Library/CoreServices/pbs"


def update_services() -> None:
    """Ask macOS to read the Services folder again, so Finder shows the change now."""
    subprocess.run([_PBS, "-update"], timeout=10, check=True, capture_output=True)  # noqa: S603


def script(program: Path) -> str:
    """The shell script of the action: the program, quoted for the shell, and every file."""
    return f'exec {shlex.quote(str(program))} {CHOOSE} "$@"'


def _info() -> dict[str, object]:
    service = {
        "NSIconName": IMAGE,
        "NSMenuItem": {"default": TITLE},
        "NSMessage": "runWorkflowAsService",
        "NSRequiredContext": {"NSApplicationIdentifier": _FINDER},
        "NSSendFileTypes": ["public.data"],  # files, not folders
    }
    return {"NSServices": [service]}


def _workflow(program: Path) -> dict[str, object]:
    command = script(program)
    names = ["COMMAND_STRING", "CheckedForUserDefaultShell", "inputMethod", "shell", "source"]
    action = {
        "AMAccepts": {**_STRINGS, "Optional": True},
        "AMActionVersion": _ACTION_VERSION,
        "AMApplication": ["Automator"],
        "AMParameterProperties": {name: {} for name in names},
        "AMProvides": _STRINGS,
        "ActionBundlePath": _ACTION,
        "ActionName": "Run Shell Script",
        "ActionParameters": {
            "COMMAND_STRING": command,
            "CheckedForUserDefaultShell": True,
            "inputMethod": _AS_ARGUMENTS,
            "shell": "/bin/sh",
            "source": "",
        },
        "BundleIdentifier": "com.apple.RunShellScript",
        "CFBundleVersion": _ACTION_VERSION,
        "CanShowSelectedItemsWhenRun": False,
        "CanShowWhenRun": True,
        "Category": ["AMCategoryUtilities"],
        "Class Name": "RunShellScriptAction",
        "InputUUID": "6A8E4C9B-3F1D-4B52-9C1E-0D7A2B5E8F31",
        "Keywords": ["Shell", "Script", "Command", "Run", "Unix"],
        "OutputUUID": "1F2C7D84-5A3B-4E69-8B0C-9E4D6A1F7C52",
        "UUID": "C3B9E1A7-8D24-4F6B-A05E-2B7C9D1E4F63",
        "UnlocalizedApplications": ["Automator"],
        "isViewVisible": 1,
        "location": "309.000000:305.000000",
        "nibPath": f"{_ACTION}/Contents/Resources/Base.lproj/main.nib",
    }
    meta = {
        "applicationBundleIDsByPath": {_FINDER_PATH: _FINDER},
        "applicationPaths": [_FINDER_PATH],
        "inputTypeIdentifier": _FILES,
        "outputTypeIdentifier": _NOTHING,
        "presentationMode": 15,
        "processesInput": False,
        "serviceApplicationBundleID": _FINDER,
        "serviceApplicationPath": _FINDER_PATH,
        "serviceInputTypeIdentifier": _FILES,
        "serviceOutputTypeIdentifier": _NOTHING,
        "serviceProcessesInput": False,
        "systemImageName": "NSActionTemplate",
        "useAutomaticInputType": False,
        "workflowTypeIdentifier": "com.apple.Automator.servicesMenu",
    }
    return {
        "AMApplicationBuild": "523",
        "AMApplicationVersion": "2.10",
        "AMDocumentVersion": "2",
        "actions": [{"action": action, "isViewVisible": 1}],
        "connectors": {},
        "workflowMetaData": meta,
    }


def _xml(data: dict[str, object]) -> str:
    return plistlib.dumps(data, fmt=plistlib.FMT_XML).decode("utf-8")


class MacMenu:
    """Writes, removes and finds the Quick Action in a Services folder."""

    def __init__(
        self, services: Path, command: Path, pbs: Callable[[], None] = update_services
    ) -> None:
        self._services = services
        self._command = command
        self._pbs = pbs

    @property
    def bundle(self) -> Path:
        """The Quick Action's folder."""
        return self._services / BUNDLE

    def entries(self) -> Values:
        """The bundle's files, relative path -> {"": text} or {"base64": image}; may be none.

        None when nothing can be converted. The image is base64 so the record compares it like the
        plists.
        """
        from convertly_cli.integrate.menu import build_menu

        if not build_menu():
            return {}
        image = base64.b64encode(_IMAGE_FILE.read_bytes()).decode("ascii")
        return {
            INFO: {"": _xml(_info())},
            WORKFLOW: {"": _xml(_workflow(self._command))},
            RESOURCE: {"base64": image},
        }

    def write(self, values: Values) -> None:
        """Replace the whole bundle with `values`, then tell Finder."""
        self._delete()
        for relative, named in values.items():
            path = self.bundle / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            if "base64" in named:
                path.write_bytes(base64.b64decode(named["base64"]))
            else:
                path.write_text(named[""], encoding="utf-8", newline="\n")
        self._refresh()

    def remove(self) -> list[str]:
        """Delete the bundle, whichever environment wrote it; returns it if it was there."""
        removed = [str(self.bundle)] if self.present() else []
        self._delete()
        self._refresh()
        return removed

    def present(self) -> bool:
        """True if the bundle is there."""
        return self.bundle.exists() or self.bundle.is_symlink()

    def _delete(self) -> None:
        if self.bundle.is_symlink() or self.bundle.is_file():
            self.bundle.unlink()
        elif self.bundle.is_dir():
            shutil.rmtree(self.bundle)

    def _refresh(self) -> None:
        """`pbs -update`; the bundle is right either way, so a failure is only logged."""
        try:
            self._pbs()
        except Exception:
            logger.debug("could not refresh the Services menu", exc_info=True)
