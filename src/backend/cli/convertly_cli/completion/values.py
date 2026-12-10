"""Values offered by tab completion. Every name comes from core, never from a list written here."""

import functools
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from click.shell_completion import CompletionItem

from convertly_core.errors import ConvertlyError
from convertly_core.formats import CATEGORIES, detect_format
from convertly_core.framework import registry
from convertly_core.framework.catalog import format_names, targets_for

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    import click

    type Callback = Callable[[click.Context, click.Parameter, str], list[CompletionItem]]

logger = logging.getLogger(__name__)


def safe(fn: Callback) -> Callback:
    """Wrap a completion callback so that an error gives no items instead of a traceback."""

    @functools.wraps(fn)
    def wrapper(
        ctx: click.Context, param: click.Parameter, incomplete: str
    ) -> list[CompletionItem]:
        try:
            return fn(ctx, param, incomplete)
        except Exception:
            logger.debug("completion failed", exc_info=True)
            return []

    return wrapper


def detect_source(file: str | Path | None) -> str | None:
    """The format of `file`, or None when it is not a readable file of a known format."""
    if file is None or not Path(file).is_file():
        return None
    try:
        return detect_format(Path(file))
    except ConvertlyError, OSError:
        return None


def paths(incomplete: str) -> list[CompletionItem]:
    """Let the shell complete a path for the word being typed."""
    return [CompletionItem(incomplete, type="file")]


def _matching(
    values: Iterable[str], incomplete: str, helps: dict[str, str] | None = None
) -> list[CompletionItem]:
    typed = incomplete.lower()
    return [
        CompletionItem(v, help=(helps or {}).get(v))
        for v in sorted(set(values))
        if v.startswith(typed)
    ]


def _converter_names() -> list[str]:
    return [cls.name for cls in registry.classes()]


@safe
def targets(ctx: click.Context, _param: click.Parameter, incomplete: str) -> list[CompletionItem]:
    """`convert --to`: what the typed file can become, or every target when it is not known."""
    source = detect_source(ctx.params.get("file"))
    if source is None:
        return _matching((t for cls in registry.classes() for t in cls.targets), incomplete)
    found = [t for t in targets_for(source) if t.available]
    return _matching((t.format for t in found), incomplete, {t.format: t.converter for t in found})


@safe
def format_names_items(
    _ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[CompletionItem]:
    """Every format name and alias."""
    return _matching(format_names(), incomplete)


@safe
def categories(
    _ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[CompletionItem]:
    """Every format category."""
    return _matching(CATEGORIES, incomplete)


@safe
def converters(
    _ctx: click.Context, _param: click.Parameter, incomplete: str
) -> list[CompletionItem]:
    """Every converter name."""
    return _matching(_converter_names(), incomplete)


@safe
def query(_ctx: click.Context, _param: click.Parameter, incomplete: str) -> list[CompletionItem]:
    """`formats QUERY`: formats, aliases, categories and converters, and paths (it may be a file)."""
    names = [*format_names(), *CATEGORIES, *_converter_names()]
    return [*_matching(names, incomplete), *paths(incomplete)]
