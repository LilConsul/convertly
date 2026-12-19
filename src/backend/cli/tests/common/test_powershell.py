from pathlib import Path

import pytest

import convertly_cli
from convertly_cli.common import notify, powershell
from convertly_cli.convert import undo

_PACKAGE = Path(convertly_cli.__file__).parent
_SCRIPTS = sorted(_PACKAGE.rglob("ps1/*.ps1"))


def test_the_scripts_live_in_ps1_folders() -> None:
    names = {path.relative_to(_PACKAGE).as_posix() for path in _SCRIPTS}
    assert names == {"clip/ps1/copy.ps1", "common/ps1/toast.ps1", "convert/ps1/shell_copy.ps1"}


@pytest.mark.parametrize("path", _SCRIPTS, ids=lambda path: path.name)
def test_a_script_is_plain_ascii_with_lf_endings(path: Path) -> None:
    data = path.read_bytes()
    assert data.isascii()
    assert b"\r" not in data
    assert data.endswith(b"\n")


def test_the_command_runs_the_script_text_not_its_file() -> None:
    argv = powershell.command("convertly_cli.common", "toast.ps1")
    # Path joins with "/" off Windows; the folders are what matter.
    assert argv[0].replace("\\", "/").endswith("System32/WindowsPowerShell/v1.0/powershell.exe")
    assert argv[1:4] == ["-NoProfile", "-NonInteractive", "-Command"]
    assert argv[4] == (_PACKAGE / "common" / "ps1" / "toast.ps1").read_text(encoding="utf-8")
    assert "-File" not in argv


def test_the_toast_and_the_shell_copy_use_their_files() -> None:
    toast, _ = notify.command_for(notify.Notice("t", "b"), "win32", notify.APP_ID)
    assert toast[-1] == powershell.script("convertly_cli.common", "toast.ps1")
    copy, _ = undo.ShellCopy(flags=undo.UNDO_FLAGS).command(Path("s"), Path("f"), wait=1)
    assert copy[-1] == powershell.script("convertly_cli.convert", "shell_copy.ps1")
