"""The macOS Finder Quick Action bundle in the user's Library/Services folder."""

import plistlib
import shlex
import shutil
import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

type Values = dict[str, dict[str, str]]

TITLE = "Convert with Convertly…"
BUNDLE = "Convert with Convertly.workflow"
CHOOSE = "--choose"


def update_services() -> None:
    """Ask macOS to reload the Services menu."""
    subprocess.run(
        ["/System/Library/CoreServices/pbs", "-update"],
        timeout=10,
        check=True,
    )


class MacMenu:
    """Writes one Automator Quick Action into the current user's Services folder."""

    def __init__(
        self,
        services: Path,
        command: Path,
        pbs: Callable[[], None] = update_services,
    ) -> None:
        self._services = services
        self._command = command
        self._pbs = pbs

    @property
    def bundle(self) -> Path:
        return self._services / BUNDLE

    def entries(self) -> Values:
        """The two plist files of the bundle, or no bundle when no converter can run."""
        from convertly_cli.integrate.menu import build_menu

        if not build_menu():
            return {}
        script = f'exec {shlex.quote(str(self._command))} --choose "$@"'
        info = {
            "NSServices": [
                {
                    "NSMenuItem": {"default": TITLE},
                    "NSMessage": "runWorkflowAsService",
                    "NSRequiredContext": {
                        "NSApplicationIdentifier": "com.apple.finder",
                    },
                    "NSSendFileTypes": ["public.data"],
                }
            ]
        }
        workflow = {
            "AMApplicationBuild": "Automator",
            "actions": [
                {
                    "action": {
                        "ActionParameters": {
                            "CheckedForUserDefaultShell": True,
                            "inputMethod": 1,
                            "shell": "/bin/sh",
                            "source": script,
                            "COMMAND_STRING": script,
                        },
                        "ActionBundlePath": "/System/Library/Automator/Run Shell Script.action",
                    }
                }
            ],
            "inputMethod": 1,
            "serviceApplicationBundleID": "com.apple.finder",
            "serviceInputTypeIdentifier": "com.apple.Automator.fileSystemObject",
            "workflowMetaData": {
                "workflowTypeIdentifier": "com.apple.Automator.servicesMenu",
            },
        }
        return {
            "Contents/Info.plist": {"": plistlib.dumps(info, fmt=plistlib.FMT_XML).decode("utf-8")},
            "Contents/document.wflow": {
                "": plistlib.dumps(workflow, fmt=plistlib.FMT_XML).decode("utf-8")
            },
        }

    def write(self, values: Values) -> None:
        """Replace the whole bundle, then refresh Finder as best-effort."""
        if self.bundle.is_symlink() or self.bundle.is_file():
            self.bundle.unlink(missing_ok=True)
        else:
            shutil.rmtree(self.bundle, ignore_errors=True)
        for relative, named in values.items():
            path = self.bundle / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(named[""], encoding="utf-8", newline="\n")
        self._refresh()

    def remove(self) -> list[str]:
        """Remove the whole bundle and refresh Finder as best-effort."""
        removed = [str(self.bundle)] if self.bundle.exists() else []
        if self.bundle.is_symlink() or self.bundle.is_file():
            self.bundle.unlink(missing_ok=True)
        else:
            shutil.rmtree(self.bundle, ignore_errors=True)
        self._refresh()
        return removed

    def present(self) -> bool:
        return self.bundle.exists()

    def _refresh(self) -> None:
        try:
            self._pbs()
        except Exception:
            import logging

            logging.getLogger(__name__).debug("could not refresh macOS Services", exc_info=True)
