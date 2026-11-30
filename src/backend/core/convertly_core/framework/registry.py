"""Registry of converter classes, keyed by name and by (source, target) format pair."""

import importlib
import inspect
from typing import Any, NamedTuple

from convertly_core.errors import UnsupportedConversion
from convertly_core.formats import FORMATS, normalize_format
from convertly_core.framework.converter import Converter
from convertly_core.framework.requirements import check


class Conversion(NamedTuple):
    """A conversion that works on this machine.

    Attributes:
        source: Canonical source format.
        target: Canonical target format.
        converter: Name of the converter that does it.
    """

    source: str
    target: str
    converter: str


class Unavailable(NamedTuple):
    """A registered conversion whose requirements are missing.

    Attributes:
        source: Canonical source format.
        target: Canonical target format.
        converter: Name of the converter.
        reason: What is missing and how to fix it.
    """

    source: str
    target: str
    converter: str
    reason: str


_by_name: dict[str, type[Converter]] = {}
_by_pair: dict[tuple[str, str], type[Converter]] = {}
_loaded = False


def _load() -> None:
    """Import every converter module once, so callers never depend on import order."""
    global _loaded
    if not _loaded:
        _loaded = True
        importlib.import_module("convertly_core.converters")


def register[C: type[Converter]](cls: C) -> C:
    """Class decorator: validate `cls` and add it to the registry."""
    if inspect.isabstract(cls):
        raise ValueError(f"{cls.__name__} is abstract and cannot be registered")
    for attr in ("name", "sources", "targets"):
        if not hasattr(cls, attr) or attr in cls.model_fields:
            raise ValueError(f"{cls.__name__} must define ClassVar {attr!r}")
    unknown = (cls.sources | cls.targets) - FORMATS.keys()
    if unknown:
        raise ValueError(f"{cls.__name__} uses non-canonical formats: {sorted(unknown)}")
    if cls.name in _by_name:
        raise ValueError(f"A converter named {cls.name!r} is already registered")
    pairs = {(s, t) for s in cls.sources for t in cls.targets}
    taken = sorted(p for p in pairs if p in _by_pair)
    if taken:
        raise ValueError(f"{cls.name!r} claims pairs already registered: {taken}")
    _by_name[cls.name] = cls
    _by_pair.update(dict.fromkeys(pairs, cls))
    return cls


def classes() -> list[type[Converter]]:
    """All registered converter classes, available or not, in registration order."""
    _load()
    return list(_by_name.values())


def find(source: str, target: str) -> type[Converter]:
    """Find the converter for a format pair.

    Args:
        source: Source format name or alias.
        target: Target format name or alias.

    Returns:
        The converter class. It may still be unavailable; `Converter.run` checks that.

    Raises:
        UnsupportedConversion: If no converter handles the pair or a format is unknown.
    """
    _load()
    try:
        return _by_pair[(normalize_format(source), normalize_format(target))]
    except KeyError, ValueError:
        raise UnsupportedConversion(f"No conversion from {source} to {target}") from None


def _reason(cls: type[Converter]) -> str | None:
    for req in cls.requires:
        if (reason := check(req)) is not None:
            return reason
    return None


def supported() -> list[Conversion]:
    """Conversions that will actually work on this machine."""
    _load()
    return sorted(
        Conversion(s, t, cls.name) for (s, t), cls in _by_pair.items() if _reason(cls) is None
    )


def unavailable() -> list[Unavailable]:
    """Registered conversions whose requirements are missing, with the reason."""
    _load()
    return sorted(
        Unavailable(s, t, cls.name, reason)
        for (s, t), cls in _by_pair.items()
        if (reason := _reason(cls)) is not None
    )


def describe(name: str) -> dict[str, Any]:
    """JSON schema of a converter's options (snake_case keys) for forms and help."""
    _load()
    try:
        cls = _by_name[name]
    except KeyError:
        raise UnsupportedConversion(f"No converter named {name}") from None
    return cls.model_json_schema(by_alias=False)
