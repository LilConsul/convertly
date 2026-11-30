"""What a converter needs to run: external programs and Python modules.

Each requirement checks itself and explains a failure in a way the user can act on.
"""

import functools
import importlib.util
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import override

from convertly_core.settings import get_settings


class Requirement(ABC):
    """Something a converter needs. Subclass it for a new kind of check."""

    @abstractmethod
    def missing_reason(self) -> str | None:
        """Check whether the requirement is met.

        Returns:
            None when available, otherwise a one-line reason that says how to fix it.
        """


@dataclass(frozen=True)
class Program(Requirement):
    """An external program, located through a `CoreSettings` field.

    Example:
        ``Program("ffmpeg_path")`` -> "ffmpeg not found (set CONVERTLY_FFMPEG_PATH)".

    Attributes:
        setting: Name of the `CoreSettings` field that holds the program's path or name.
    """

    setting: str

    @override
    def missing_reason(self) -> str | None:
        value = getattr(get_settings(), self.setting)
        if shutil.which(value):
            return None
        return f"{value} not found (set CONVERTLY_{self.setting.upper()})"


@dataclass(frozen=True)
class Module(Requirement):
    """A Python module installed through a `convertly-core` extra.

    Example:
        ``Module("PIL", extra="image", package="Pillow")``
        -> "Pillow not installed (install convertly-core[image])".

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
        return f"{self.package or self.module} not installed (install convertly-core[{self.extra}])"


@functools.cache
def check(req: Requirement) -> str | None:
    """Cached `req.missing_reason()`, kept for the life of the process.

    Args:
        req: The requirement to check.

    Returns:
        None when available, otherwise the reason it is missing.
    """
    return req.missing_reason()


def clear_cache() -> None:
    """Forget cached checks (after installing something, and in tests)."""
    check.cache_clear()
