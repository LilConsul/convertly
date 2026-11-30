"""What a converter needs to run (Python modules from `convertly-core` extras).

Each requirement checks itself and explains a failure in a way the user can act on.
"""

import functools
import importlib.util
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import override


class Requirement(ABC):
    """Something a converter needs. Subclass it for a new kind of check."""

    @abstractmethod
    def missing_reason(self) -> str | None:
        """Check whether the requirement is met.

        Returns:
            None when available, otherwise a one-line reason that says how to fix it.
        """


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
