"""Where external programs are: a path from the settings, PATH, or the copy convertly installed.

`convertly install` (in the CLI) puts its copy at `managed_path`; core only looks there.
"""

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from convertly_core.core_settings import core_settings

if TYPE_CHECKING:
    from collections.abc import Mapping

OVERRIDE_VAR = "CONVERTLY_TOOLS_DIR"


class ProgramPathError(Exception):
    """A path from the settings that leads to no program."""


@dataclass(frozen=True, slots=True)
class Found:
    """A program that can be run, and where it was found.

    Attributes:
        path: Absolute path of the executable.
        origin: ``setting`` (``CONVERTLY_<NAME>_PATH``), ``path`` (PATH) or ``managed``
            (installed by ``convertly install``).
    """

    path: Path
    origin: Literal["setting", "path", "managed"]


def tools_dir(env: Mapping[str, str] = os.environ) -> Path:
    """`$CONVERTLY_TOOLS_DIR`, else `convertly/tools` in the user's local data folder."""
    if override := env.get(OVERRIDE_VAR, ""):
        return Path(override)
    if sys.platform == "win32":
        local = env.get("LOCALAPPDATA", "")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        xdg = Path(env.get("XDG_DATA_HOME", ""))
        base = xdg if xdg.is_absolute() else Path.home() / ".local" / "share"
    return base / "convertly" / "tools"


def managed_path(name: str) -> Path:
    """Where convertly's own copy of program `name` is, installed or not."""
    return tools_dir() / name / (f"{name}.exe" if sys.platform == "win32" else name)


def locate(name: str) -> Found | None:
    """Find program `name`: its setting, then PATH, then convertly's own copy.

    Raises:
        ProgramPathError: The setting is given but leads to no program. Falling back to another
            copy would hide the mistake.
    """
    setting = getattr(core_settings, f"{name}_path", None)
    if isinstance(setting, Path):
        if not _is_program(setting):
            variable = f"CONVERTLY_{name.upper()}_PATH"
            raise ProgramPathError(f"{variable} points to {setting}, which is not a program")
        return Found(setting.absolute(), "setting")
    if (on_path := _on_path(name)) is not None:
        return Found(on_path, "path")
    return locate_managed(name)


def locate_managed(name: str) -> Found | None:
    """Find only the executable installed by convertly."""
    own = managed_path(name)
    return Found(own, "managed") if _is_program(own) else None


def _is_program(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _on_path(name: str) -> Path | None:
    """`name` in an absolute PATH folder.

    Folder by folder and by full path, because on Windows `shutil.which` tries the current folder
    first for a bare name, and a downloaded file there could pose as the program.
    """
    if Path(name).is_absolute():
        return Path(name) if _is_program(Path(name)) else None
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(entry.strip('"'))
        if not folder.is_absolute():
            continue
        if (found := shutil.which(folder / name)) is not None:
            return Path(found)
    return None
