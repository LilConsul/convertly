"""What a converter needs to run: Python modules (`convertly-core` extras) and programs on PATH.

Each requirement checks itself and explains a failure in a way the user can act on. Only programs
with a minimum version need a version probe during conversion.
"""

import functools
import importlib.metadata
import importlib.util
import re
import subprocess
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal, override

from convertly_core.framework.programs import Found, ProgramPathError, locate, locate_managed
from convertly_core.install_hint import reinstall_command

type OsName = Literal["windows", "macos", "linux"]


def current_os() -> OsName:
    """The operating system, as the names `Program.install` uses."""
    match sys.platform:
        case "win32" | "cygwin":
            return "windows"
        case "darwin":
            return "macos"
        case _:
            return "linux"


class Requirement(ABC):
    """Something a converter needs. Subclass it for a new kind of check."""

    @abstractmethod
    def missing_reason(self) -> str | None:
        """Check whether the requirement is met.

        Returns:
            None when available, otherwise a one-line reason that says how to fix it.
        """

    @property
    @abstractmethod
    def label(self) -> str:
        """Display name, e.g. ``"Pillow"`` or ``"ffmpeg"``."""

    @property
    @abstractmethod
    def kind(self) -> Literal["module", "program"]:
        """What sort of requirement this is."""

    def version(self) -> str | None:
        """The installed version for display, or None when unknown or not installed."""
        return None

    @abstractmethod
    def install_hint(self) -> str:
        """The command or step that installs it."""


@dataclass(frozen=True)
class Module(Requirement):
    """A Python module installed through a `convertly-core` extra.

    Example:
        ``Module("PIL", extra="image", package="Pillow")``
        -> "Pillow not installed (install: pipx reinstall convertly-cli)" in a pipx install.

    Attributes:
        module: Importable module name.
        extra: The `convertly-core` extra that installs it.
        package: Display name of the distribution, when it differs from the module.
    """

    module: str
    extra: str
    package: str | None = None

    @override
    def missing_reason(self) -> str | None:
        try:
            found = importlib.util.find_spec(self.module) is not None
        except ModuleNotFoundError:
            found = False
        if found:
            return None
        return f"{self.package or self.module} not installed (install: {self.install_hint()})"

    @property
    @override
    def label(self) -> str:
        return self.package or self.module

    @property
    @override
    def kind(self) -> Literal["module", "program"]:
        return "module"

    @override
    def version(self) -> str | None:
        try:
            return importlib.metadata.version(self.package or self.module)
        except importlib.metadata.PackageNotFoundError:
            return None

    @override
    def install_hint(self) -> str:
        return reinstall_command()


class _CairoSvg(Module):
    """CairoSVG can be installed even when its native Cairo library is missing."""

    @override
    def missing_reason(self) -> str | None:
        try:
            importlib.import_module(self.module)
        except ImportError:
            return f"Cannot import {self.label} (install: {super().install_hint()})"
        except OSError:
            return "Install the native Cairo library for SVG rendering"
        return None

    @override
    def install_hint(self) -> str:
        return f"{super().install_hint()} and install the native Cairo library"


CAIROSVG = _CairoSvg("cairosvg", extra="svg", package="CairoSVG")
PILLOW = Module("PIL", extra="image", package="Pillow")
NUMPY = Module("numpy", extra="image")
PANDAS = Module("pandas", extra="data")
CALAMINE = Module("python_calamine", extra="data", package="python-calamine")
OPENPYXL = Module("openpyxl", extra="data")
PYARROW = Module("pyarrow", extra="data")
TABULATE = Module("tabulate", extra="data")
LXML = Module("lxml", extra="data")


@dataclass(frozen=True)
class Program(Requirement):
    """An external program: from its setting, PATH or convertly's own copy (see `programs`).

    Example:
        ``Program("ffmpeg", install=(("windows", "winget install ffmpeg"),))``
        -> "ffmpeg not found on PATH (install: winget install ffmpeg)" on Windows.

    Attributes:
        program: Executable name.
        version_args: Arguments that make it print its version.
        install: Pairs of ``("windows" | "macos" | "linux", command)``; a tuple so the
            requirement stays hashable for `check`'s cache.
        managed: ``convertly install`` can install it, so that is the command to suggest.
    """

    program: str
    version_args: tuple[str, ...] = ("--version",)
    install: tuple[tuple[str, str], ...] = ()
    managed: bool = False
    minimum_version: tuple[int, ...] = ()

    def locate(self) -> Found | None:
        """The program this machine would run, or None when there is none.

        Raises:
            ProgramPathError: Its setting leads to no program.
        """
        found, _ = self._resolve()
        return found

    def _resolve(self) -> tuple[Found | None, str | None]:
        found = locate(self.program)
        if found is None or not self.minimum_version:
            return found, None
        problem = self._version_problem(found)
        if problem is None:
            return found, None
        if found.origin == "setting":
            variable = f"CONVERTLY_{self.program.upper()}_PATH"
            raise ProgramPathError(f"{problem}. Update or unset {variable} ({self.install_hint()})")
        if found.origin == "path" and self.managed:
            own = locate_managed(self.program)
            if own is not None and self._version_problem(own) is None:
                return own, None
        return None, f"{problem} (install: {self.install_hint()})"

    def _version_problem(self, found: Found) -> str | None:
        version = self._version(found)
        if (
            version is not None
            and re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", version)
            and tuple(map(int, version.split("."))) >= self.minimum_version
        ):
            return None
        minimum = ".".join(map(str, self.minimum_version))
        return f"{self.program} {minimum} or newer required, found {version or 'unknown version'}"

    def _command(self) -> str | None:
        if self.managed:
            return f"convertly install {self.program}"
        return dict(self.install).get(current_os())

    @override
    def missing_reason(self) -> str | None:
        try:
            found, problem = self._resolve()
            if found is not None or problem is not None:
                return problem
        except ProgramPathError as exc:
            return str(exc)
        command = self._command()
        suffix = "" if command is None else f" (install: {command})"
        return f"{self.program} not found on PATH{suffix}"

    @property
    @override
    def label(self) -> str:
        return self.program

    @property
    @override
    def kind(self) -> Literal["module", "program"]:
        return "program"

    @override
    def version(self) -> str | None:
        try:
            found = self.locate()
        except ProgramPathError:
            return None
        return self._version(found) if found else None

    def _version(self, found: Found) -> str | None:
        try:
            done = subprocess.run(  # noqa: S603
                [str(found.path), *self.version_args],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=5,
                check=False,
            )
        except OSError, subprocess.SubprocessError:
            return None
        lines = (done.stdout or done.stderr).strip().splitlines()
        if done.returncode or not lines:
            return None
        # "ffmpeg version 9.0.2 Copyright ..." names the program again and more; keep the version.
        match lines[0].split():
            case [name, "version", version, *_] if name == self.program:
                return version
            case [name, version, *_] if name == self.program and self.minimum_version:
                return version
            case _:
                return lines[0].strip()

    @override
    def install_hint(self) -> str:
        return self._command() or f"install {self.program} and put it on PATH"


FFMPEG = Program("ffmpeg", version_args=("-version",), managed=True)
PANDOC = Program("pandoc", managed=True, minimum_version=(3, 1, 6))


@functools.cache
def check(req: Requirement) -> str | None:
    """Cached `req.missing_reason()`, kept for the life of the process.

    Args:
        req: The requirement to check.

    Returns:
        None when available, otherwise the reason it is missing.
    """
    return req.missing_reason()


@functools.cache
def setting_is_broken(program: Program) -> bool:
    """Whether the setting for `program` leads to no program; cached like `check`."""
    try:
        program.locate()
    except ProgramPathError:
        return True
    return False


def clear_cache() -> None:
    """Forget cached checks (after installing something, and in tests)."""
    check.cache_clear()
    setting_is_broken.cache_clear()
