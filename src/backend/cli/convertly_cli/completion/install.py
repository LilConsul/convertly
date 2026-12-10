"""Write a shell's completion script and hook it into the shell's start-up file, once; or undo both."""

import codecs
import contextlib
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import click

MARKER = "# convertly completion"
# The line after MARKER is ours when it loads one of our scripts. Loose on purpose: it must also
# match older unguarded `source ...` lines and scripts in another folder.
_LOADS_SCRIPT = re.compile(r"completion\.(?:bash|zsh|ps1)\b")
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


@dataclass(frozen=True, slots=True)
class Removed:
    """What `uninstall` took away: deleted scripts, and start-up files the hook line left."""

    shell: str
    files: tuple[Path, ...]
    unhooked: tuple[Path, ...]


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
    profiles = powershell_profiles(first_only=True)
    return profiles[0] if profiles else None


def powershell_profiles(*, first_only: bool = False) -> list[Path]:
    """The all-hosts profiles of PowerShell 7 and 5.1 that can be found, without repeats."""
    found: list[Path] = []
    for exe in ("pwsh", "powershell"):
        out = powershell_eval(exe, "$PROFILE.CurrentUserAllHosts")
        if out is not None and Path(out) not in found:
            found.append(Path(out))
            if first_only:
                break
    return found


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
            quoted = "'{}'".format(str(script).replace("'", "''"))
            # Guarded, so a leftover line stays quiet once the script is deleted.
            return profile, f"if (Test-Path -LiteralPath {quoted}) {{ . {quoted} }}"
        case _:
            quoted = shlex.quote(str(script))
            return rc_file(shell), f"if [ -f {quoted} ]; then source {quoted}; fi"


def rc_file(shell: str) -> Path:
    """Bash's or zsh's start-up file."""
    return Path.home() / f".{shell}rc"


def hook_files(shell: str) -> list[Path]:
    """Every start-up file that may hold the hook for `shell`: both PowerShell profiles."""
    match shell:
        case "fish":
            return []
        case "powershell":
            return powershell_profiles()
        case _:
            return [rc_file(shell)]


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


def _without_hook(text: str) -> tuple[str, str | None] | None:
    """`text` without the MARKER line and the line after it when that one loads our script.

    Returns the rest of the text and the removed hook line (None if the next line is someone
    else's), or None when `text` has no MARKER line.
    """
    lines = text.splitlines(keepends=True)
    for i, current in enumerate(lines):
        if current.strip() == MARKER:
            end, loaded = i + 1, None
            if end < len(lines) and _LOADS_SCRIPT.search(lines[end]):
                loaded = lines[end].rstrip("\r\n")
                end += 1
            return "".join(lines[:i] + lines[end:]), loaded
    return None


def _write(file: Path, text: str, encoding: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("w", encoding=encoding, newline="") as f:
        f.write(text)


def append_hook(file: Path, line: str) -> bool:
    """Add MARKER and `line` to `file`, keeping its encoding and line endings; False if there.

    An older hook line (another script path, or one written before the guard) is replaced.

    Raises:
        HookError: `file` is not UTF-8 and `line` is not plain ASCII, so it cannot be written in
            the file's own encoding.
    """
    raw = file.read_bytes() if file.exists() else b""
    encoding = _encoding(file, raw)
    if encoding == "latin-1" and not line.isascii():
        raise HookError(f"cannot add to {file}: it is not saved as UTF-8")
    text = raw.decode(encoding)
    if (old := _without_hook(text)) is not None:
        rest, loaded = old
        if loaded == line:
            return False
        text = rest
    nl = "\r\n" if "\r\n" in text else "\n"
    if text and not text.endswith("\n"):
        text += nl
    _write(file, f"{text}{MARKER}{nl}{line}{nl}", encoding)
    return True


def remove_hook(file: Path) -> bool:
    """Take MARKER and the hook line out of `file`, keeping everything else byte for byte."""
    if not file.is_file():
        return False
    raw = file.read_bytes()
    encoding = _encoding(file, raw)
    found = _without_hook(raw.decode(encoding))
    if found is None:
        return False
    _write(file, found[0], encoding)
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


def uninstall(shell: str) -> Removed:
    """Delete the script for `shell` and take its hook out of every start-up file that has it."""
    script = script_path(shell)
    files: tuple[Path, ...] = ()
    if script.is_file():
        script.unlink()
        files = (script,)
    unhooked = tuple(file for file in hook_files(shell) if remove_hook(file))
    return Removed(shell, files, unhooked)


def remove_data_dir() -> None:
    """Remove convertly's data folder if nothing else is left in it."""
    with contextlib.suppress(OSError):
        data_dir().rmdir()
