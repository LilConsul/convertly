"""Show a `Notice` on this system: a toast on Windows, `osascript` on macOS, `notify-send` elsewhere.

The text reaches the program as data (environment variables or separate arguments), never as
part of a script, so a file name with quotes, `$` or markup cannot change what runs. A notice
that cannot be shown is a warning and never an error: `show` does not raise.
"""

import html
import logging
import os
import subprocess
import sys
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path

logger = logging.getLogger(__name__)

APP_ID = "Convertly"
APP_ID_KEY = rf"AppUserModelId\{APP_ID}"
r"""Where `integrate install` registers the app ID, below `Software\Classes`."""
NO_WINDOW_VAR = "CONVERTLY_NO_WINDOW"
"""Set by `convertlyw`: nobody sees a terminal, so a failure that cannot be toasted gets a message box."""

_TIMEOUT_SECONDS = 10
_POWERSHELL_APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
_REGISTERED_KEY = rf"Software\Classes\{APP_ID_KEY}"
_MB_OK_ICONERROR = 0x10
# Nothing of ours has a window in front, so the box would open behind the others.
_MB_SETFOREGROUND = 0x10000
_MB_TOPMOST = 0x40000
_TOAST_SCRIPT = """\
$ErrorActionPreference = 'Stop'
$manager = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$xml = $manager::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$text = $xml.GetElementsByTagName('text')
[void]$text.Item(0).AppendChild($xml.CreateTextNode($env:CONVERTLY_TITLE))
[void]$text.Item(1).AppendChild($xml.CreateTextNode($env:CONVERTLY_BODY))
$manager::CreateToastNotifier($env:CONVERTLY_APP_ID).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""
_OSASCRIPT = (
    "on run argv",
    "display notification (item 2 of argv) with title (item 1 of argv)",
    "end run",
)


@dataclass(frozen=True, slots=True)
class Notice:
    """What to tell the user; an `error` is worth a message box if no toast can be shown."""

    title: str
    body: str
    error: bool = False


def command_for(notice: Notice, platform: str, app_id: str) -> tuple[list[str], dict[str, str]]:
    """The program to start for `notice` on `platform`, and the variables to add to its environment."""
    match platform:
        case "win32":
            root = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
            powershell = root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            argv = [str(powershell), "-NoProfile", "-NonInteractive", "-Command", _TOAST_SCRIPT]
            env = {
                "CONVERTLY_TITLE": notice.title,
                "CONVERTLY_BODY": notice.body,
                "CONVERTLY_APP_ID": app_id,
            }
            return argv, env
        case "darwin":
            script = [part for line in _OSASCRIPT for part in ("-e", line)]
            return ["osascript", *script, notice.title, notice.body], {}
        case _:
            body = html.escape(notice.body, quote=False)  # notify-send reads the body as markup
            return ["notify-send", f"--app-name={APP_ID}", "--", notice.title, body], {}


def show(notice: Notice) -> bool:
    """Show `notice`; True if it was shown. Never raises: a failure is logged as a warning.

    With `NO_WINDOW_VAR` set, an error notice that could not be shown becomes a message box.
    """
    notice = _cleaned(notice)
    shown = _run(notice)
    if not shown and notice.error and os.environ.get(NO_WINDOW_VAR) is not None:
        try:
            _message_box(notice)
        except Exception:
            logger.warning("could not show a message box", exc_info=True)
    return shown


def _run(notice: Notice) -> bool:
    try:
        argv, extra = command_for(notice, sys.platform, _app_id())
        done = subprocess.run(  # noqa: S603 - an argument list, no shell; the text is data
            argv,
            env={**os.environ, **extra},
            stdin=subprocess.DEVNULL,  # ours may be an invalid handle when Explorer started us
            capture_output=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except (
        Exception
    ):  # `show` never raises: a NUL or a lone surrogate raises ValueError or UnicodeEncodeError
        logger.warning("could not show a notification", exc_info=True)
        return False
    if done.returncode != 0:
        logger.warning(
            "%s could not show a notification (exit status %s)", argv[0], done.returncode
        )
        return False
    return True


def _app_id() -> str:
    """Our own app id on Windows if `integrate install` registered it, else PowerShell's."""
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REGISTERED_KEY):
                return APP_ID
        except OSError:
            pass
    return _POWERSHELL_APP_ID


def _cleaned(notice: Notice) -> Notice:
    """`notice` without control characters; a line break or tab becomes a space."""
    return replace(notice, title=_clean(notice.title), body=_clean(notice.body))


def _clean(text: str) -> str:
    return "".join(
        " " if char in "\r\n\t" else char
        for char in text
        if char in "\r\n\t" or unicodedata.category(char) != "Cc"
    )


def _message_box(notice: Notice) -> None:
    """Show `notice` in a Windows message box; nothing elsewhere."""
    if sys.platform == "win32":
        import ctypes

        flags = _MB_OK_ICONERROR | _MB_SETFOREGROUND | _MB_TOPMOST
        ctypes.windll.user32.MessageBoxW(None, notice.body, notice.title, flags)
