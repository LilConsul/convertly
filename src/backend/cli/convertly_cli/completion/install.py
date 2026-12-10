"""Write a shell's completion script and hook it into the shell's start-up file, once."""

import codecs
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


class HookNotFoundError(Exception):
    """The shell's start-up file cannot be found."""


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


def powershell_profile() -> Path | None:
    """The current user's all-hosts PowerShell profile; PowerShell 7 first, then 5.1."""
    for exe in ("pwsh", "powershell"):
        found = shutil.which(exe)
        if found is None:
            continue
        try:
            out = subprocess.run(  # noqa: S603 - fixed arguments, no shell
                [found, "-NoProfile", "-Command", "$PROFILE.CurrentUserAllHosts"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            ).stdout.strip()
        except OSError, subprocess.TimeoutExpired:
            continue
        if out:
            return Path(out)
    return None


def script_path(shell: str) -> Path:
    """Where the script for `shell` is written. Fish loads its completions folder by itself."""
    if shell == "fish":
        return Path.home() / ".config" / "fish" / "completions" / "convertly.fish"
    return data_dir() / f"completion.{_EXTENSIONS[shell]}"


def hook(shell: str, script: Path) -> tuple[Path, str] | None:
    """The start-up file that must load `script`, and the line that loads it; None for fish."""
    match shell:
        case "fish":
            return None
        case "powershell":
            profile = powershell_profile()
            if profile is None:
                raise HookNotFoundError("cannot find your PowerShell profile")
            return profile, ". '{}'".format(str(script).replace("'", "''"))
        case _:
            return Path.home() / f".{shell}rc", f"source {shlex.quote(str(script))}"


def _encoding(raw: bytes) -> str:
    return next((name for bom, name in _BOMS if raw.startswith(bom)), "utf-8")


def append_hook(file: Path, line: str) -> bool:
    """Add MARKER and `line` to `file`, keeping its encoding and line endings; False if there."""
    raw = file.read_bytes() if file.exists() else b""
    encoding = _encoding(raw)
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
