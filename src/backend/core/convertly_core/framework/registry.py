"""Registry of converter classes, keyed by name and by (source, target) format pair."""

import difflib
import functools
import importlib
import inspect
from typing import TYPE_CHECKING, Any, NamedTuple

from convertly_core.errors import UnsupportedConversionError
from convertly_core.formats import FORMATS, normalize_format
from convertly_core.framework.converter import Converter
from convertly_core.framework.requirements import Requirement, check

if TYPE_CHECKING:
    from collections.abc import Iterable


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


@functools.cache
def _load() -> None:
    """Import every converter module once, so callers never depend on import order."""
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
    for pair in pairs:
        _by_pair[pair] = cls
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
        UnsupportedConversionError: If no converter handles the pair or a format is unknown.
    """
    from convertly_core.framework import catalog  # avoids a cycle: catalog imports registry

    _load()
    message = f"No conversion from {source} to {target}"
    names: list[str] = []
    for name in (source, target):
        try:
            names.append(normalize_format(name))
        except ValueError:
            raise UnsupportedConversionError(
                message, suggestions=tuple(catalog.suggest_format(name))
            ) from None
    try:
        return _by_pair[(names[0], names[1])]
    except KeyError:
        possible = tuple(sorted(t.format for t in catalog.targets_for(names[0]) if t.available))
        raise UnsupportedConversionError(
            message, source=names[0], target=names[1], possible=possible
        ) from None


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


def available_names() -> list[str]:
    """Names of the converters whose requirements are met in this process, sorted."""
    _load()
    return sorted(name for name, cls in _by_name.items() if _reason(cls) is None)


def conversions_for(names: Iterable[str]) -> list[Conversion]:
    """Every pair owned by a converter in `names`, without checking requirements.

    For a process that learns elsewhere (a worker's heartbeat) which converters can run.
    Unknown names are ignored.
    """
    _load()
    wanted = set(names)
    return sorted(
        Conversion(s, t, cls.name) for (s, t), cls in _by_pair.items() if cls.name in wanted
    )


def unavailable() -> list[Unavailable]:
    """Registered conversions whose requirements are missing, with the reason."""
    _load()
    return sorted(
        Unavailable(s, t, cls.name, reason)
        for (s, t), cls in _by_pair.items()
        if (reason := _reason(cls)) is not None
    )


def requirement_users() -> dict[Requirement, list[str]]:
    """Every requirement of every registered converter, with the sorted names of its users.

    Keys are in first-seen order.
    """
    _load()
    users: dict[Requirement, list[str]] = {}
    for name, cls in _by_name.items():
        for req in cls.requires:
            users.setdefault(req, []).append(name)
    return {req: sorted(names) for req, names in users.items()}


def describe(name: str) -> dict[str, Any]:
    """JSON schema of a converter's options (snake_case keys) for forms and help."""
    _load()
    try:
        cls = _by_name[name]
    except KeyError:
        raise UnsupportedConversionError(
            f"No converter named {name}",
            suggestions=tuple(difflib.get_close_matches(name, _by_name, n=3)),
        ) from None
    return cls.model_json_schema(by_alias=False)


def public_properties(schema: dict[str, Any]) -> dict[str, Any]:
    """Omit write-only inputs from CLI flags and the flat catalog, including nullable secrets."""
    return {
        name: prop
        for name, prop in schema.get("properties", {}).items()
        if not any(branch.get("writeOnly") for branch in [prop, *prop.get("anyOf", [])])
    }
