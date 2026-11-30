"""What a converter needs to run: external programs and Python modules.

Each requirement checks itself and explains a failure in a way the user can act on.
"""

import functools
import importlib.util
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass

from convertly_core.settings import get_settings


class Requirement(ABC):
    @abstractmethod
    def missing_reason(self) -> str | None:
        """None when available, otherwise a one-line, actionable reason."""


@dataclass(frozen=True)
class Program(Requirement):
    setting: str
    """Name of the CoreSettings field that holds the program's path or name."""

    def missing_reason(self) -> str | None:
        value = getattr(get_settings(), self.setting)
        if shutil.which(value):
            return None
        return f"{value} not found (set CONVERTLY_{self.setting.upper()})"


@dataclass(frozen=True)
class Module(Requirement):
    module: str
    extra: str
    """The convertly-core extra that installs it."""
    package: str | None = None
    """Display name of the distribution, when it differs from the module (PIL -> Pillow)."""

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
    """Cached `req.missing_reason()` for the life of the process."""
    return req.missing_reason()


def clear_cache() -> None:
    check.cache_clear()
