"""Write a shell's completion script and hook it into the shell's start-up file, once."""

import codecs
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import click

MARKER = "# convertly completion"
_EXTENSIONS = {"bash": "bash", "zsh": "zsh", "powershell": "ps1"}
_BOMS = (
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
    (codecs.BOM_UTF8, "utf-8-sig"),
)


class HookError(Exception):
    """The shell's start-up file cannot be found or safely changed."""


@dataclass(frozen=True, slots=True)
class Installed:
    """What `install` wrote. `hook_line` is the line that loads the script (None for fish)."""

    shell: str
    script: Path
    hook_file: Path | None
    hook_line: str | None
    hook_added: bool


def data_dir() -> Path:
    """The user's data folder for convertly."""
    return Path(click.get_app_dir("convertly"))


def powershell_eval(exe: str, expression: str) -> str | None:
    """What PowerShell `exe` prints for `expression`, or None if it cannot run.

    PowerShell writes to a pipe in the console's code page, so it is told to write UTF-8:
    otherwise a non-ASCII path (a user name, a localized Documents folder) comes back garbled.
    """
    found = shutil.which(exe)
    if found is None:
        return None
    command = f"[Console]::OutputEncoding = [Text.Encoding]::UTF8; {expression}"
    try:
        out = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            [found, "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        ).stdout
    except OSError, ValueError, subprocess.TimeoutExpired:
        return None
    return out.strip() or None


def powershell_profile() -> Path | None:
    """The current user's all-hosts PowerShell profile; PowerShell 7 first, then 5.1."""
    for exe in ("pwsh", "powershell"):
        if (found := powershell_eval(exe, "$PROFILE.CurrentUserAllHosts")) is not None:
            return Path(found)
    return None


def config_home() -> Path:
    """`$XDG_CONFIG_HOME`, else `~/.config`. A relative value is ignored, as the XDG spec says."""
    xdg = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    return xdg if xdg.is_absolute() else Path.home() / ".config"


def script_path(shell: str) -> Path:
    """Where the script for `shell` is written.

    Fish needs no start-up line: it loads `<config>/fish/completions/<command>.fish` by itself
    the first time the command is completed, so the script goes straight into that folder.
    """
    if shell == "fish":
        return config_home() / "fish" / "completions" / "convertly.fish"
    return data_dir() / f"completion.{_EXTENSIONS[shell]}"


def hook(shell: str, script: Path) -> tuple[Path, str] | None:
    """The start-up file that must load `script`, and the line that loads it; None for fish."""
    match shell:
        case "fish":
            return None
        case "powershell":
            profile = powershell_profile()
            if profile is None:
                raise HookError("cannot find your PowerShell profile")
            return profile, ". '{}'".format(str(script).replace("'", "''"))
        case _:
            return Path.home() / f".{shell}rc", f"source {shlex.quote(str(script))}"


def _encoding(file: Path, raw: bytes) -> str:
    """How to read and rewrite `file`.

    A new `.ps1` gets a BOM: Windows PowerShell 5.1 reads a BOM-less script in the ANSI code
    page. A file that is not UTF-8 (an ANSI profile, a Latin-1 rc file) is read as Latin-1,
    which keeps every byte as it was.
    """
    if not raw:
        return "utf-8-sig" if file.suffix == ".ps1" else "utf-8"
    for bom, name in _BOMS:
        if raw.startswith(bom):
            return name
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return "latin-1"
    return "utf-8"


def append_hook(file: Path, line: str) -> bool:
    """Add MARKER and `line` to `file`, keeping its encoding and line endings; False if there.

    Raises:
        HookError: `file` is not UTF-8 and `line` is not plain ASCII, so it cannot be written in
            the file's own encoding.
    """
    raw = file.read_bytes() if file.exists() else b""
    encoding = _encoding(file, raw)
    if encoding == "latin-1" and not line.isascii():
        raise HookError(f"cannot add to {file}: it is not saved as UTF-8")
    text = raw.decode(encoding)
    if MARKER in text:
        return False
    nl = "\r\n" if "\r\n" in text else "\n"
    if text and not text.endswith("\n"):
        text += nl
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("w", encoding=encoding, newline="") as f:
        f.write(f"{text}{MARKER}{nl}{line}{nl}")
    return True


def install(shell: str, source: str) -> Installed:
    """Write `source` as the script for `shell` (always rewritten), then hook it in once."""
    script = script_path(shell)
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(source, encoding="utf-8", newline="\n")
    found = hook(shell, script)
    if found is None:
        return Installed(shell, script, None, None, hook_added=False)
    hook_file, line = found
    return Installed(shell, script, hook_file, line, hook_added=append_hook(hook_file, line))
