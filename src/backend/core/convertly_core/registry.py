"""Registry of available conversions, keyed by (source format, target format)."""

from collections.abc import Callable
from pathlib import Path

type Converter = Callable[[Path, Path], None]

_converters: dict[tuple[str, str], Converter] = {}


def register(source: str, target: str) -> Callable[[Converter], Converter]:
    """Decorator that registers a converter from `source` to `target` format."""

    def decorator(func: Converter) -> Converter:
        _converters[(source.lower(), target.lower())] = func
        return func

    return decorator


def supported() -> list[tuple[str, str]]:
    """All registered (source, target) pairs."""
    return sorted(_converters)


def get(source: str, target: str) -> Converter:
    try:
        return _converters[(source.lower(), target.lower())]
    except KeyError:
        msg = f"No converter from {source!r} to {target!r}"
        raise ValueError(msg) from None
