"""Build the completion catalog from the Click app and the registry, and keep its file current.

The fast path (`fast.py`) answers Tab from this catalog without importing Click or the registry.
Everything in it is generated here; nothing is written by hand.
"""

import logging
import os
from typing import TYPE_CHECKING

import click

from convertly_cli.completion import cache, values
from convertly_cli.convert.options import converter_options, dimension_flags
from convertly_core.formats import CATEGORIES
from convertly_core.framework import registry
from convertly_core.framework.catalog import format_names, targets_for

if TYPE_CHECKING:
    from collections.abc import Mapping

logger = logging.getLogger(__name__)

# The completion callbacks the fast path knows how to answer, by the name it uses for each.
_CALLBACKS = {
    values.targets: "targets",
    values.format_names_items: "formats",
    values.categories: "categories",
    values.converters: "converters",
    values.query: "query",
}


def _complete_kind(param: click.Parameter) -> str:
    """What a parameter's value completes to, in the fast path's terms; "unknown" makes it fall back."""
    custom = param._custom_shell_complete  # noqa: SLF001 - Click keeps the callback only here
    if custom is not None:
        return _CALLBACKS.get(custom, "unknown")
    kind = param.type
    if isinstance(kind, click.Choice):
        return "choices"
    if isinstance(kind, click.Path):
        return "dir" if kind.dir_okay and not kind.file_okay else "file"
    own = [
        c for c in type(kind).__mro__ if issubclass(c, click.ParamType) and c is not click.ParamType
    ]
    if any("shell_complete" in vars(c) for c in own):
        return "unknown"
    return "none"  # Click's default: no values


def _param(param: click.Parameter, dims: frozenset[str] = frozenset()) -> dict[str, object]:
    is_option = isinstance(param, click.Option)
    choices = param.type.choices if isinstance(param.type, click.Choice) else None
    return {
        "name": param.name,
        "argument": not is_option,
        "opts": list(param.opts) if is_option else [],
        "secondary": list(param.secondary_opts),
        "value": is_option and not param.is_flag and not param.count,
        "optional": is_option and param._flag_needs_value,  # noqa: SLF001 - `-t` without a value
        "multiple": param.multiple,
        "hidden": is_option and param.hidden,
        "nargs": param.nargs,
        "help": param.help if is_option else None,
        "complete": _complete_kind(param),
        "choices": None if choices is None else [str(c) for c in choices],
        "dims": bool(dims & {*param.opts, *param.secondary_opts}),
    }


def _command(command: click.Command, dims: frozenset[str]) -> dict[str, object]:
    ctx = click.Context(command, info_name=command.name)
    entry: dict[str, object] = {
        "help": command.get_short_help_str(),
        "hidden": command.hidden,
        "params": [_param(p, dims) for p in command.get_params(ctx)],
    }
    if isinstance(command, click.Group):
        entry["subcommands"] = {
            name: _command(sub, dims)
            for name in command.list_commands(ctx)
            if (sub := command.get_command(ctx, name)) is not None
        }
    return entry


def _targets() -> dict[str, dict[str, str]]:
    """Per source format, its available targets and their converter (what `values.targets` offers)."""
    found = {source: targets_for(source) for source in format_names().values()}
    return {
        source: {t.format: t.converter for t in targets if t.available}
        for source, targets in found.items()
        if targets
    }


def build(root: click.Group) -> cache.Catalog:
    """The whole catalog, ready for `json.dump`."""
    dims = dimension_flags()
    classes = registry.classes()
    pairs: dict[str, dict[str, str]] = {}
    for cls in classes:
        for source in cls.sources:
            for target in cls.targets:
                pairs.setdefault(source, {}).setdefault(target, cls.name)
    ctx = click.Context(root, info_name="convertly")
    return {
        "schema": cache.SCHEMA,
        "version": cache.current_version(),
        "group_params": [_param(p, dims) for p in root.get_params(ctx)],
        "commands": {
            name: _command(cmd, dims)
            for name in root.list_commands(ctx)
            if (cmd := root.get_command(ctx, name)) is not None
        },
        "targets": _targets(),
        "all_targets": sorted({t for cls in classes for t in cls.targets}),
        "pairs": pairs,
        "converters": {
            cls.name: [_param(o, dims) for o in converter_options(cls)] for cls in classes
        },
        "converter_names": [cls.name for cls in classes],
        "format_names": format_names(),
        "categories": list(CATEGORIES),
    }


def refresh(root: click.Group, env: Mapping[str, str] = os.environ) -> bool:
    """Rewrite the stored catalog if it differs from a fresh one; True if it wrote.

    The cache only makes Tab faster, so any error is logged and ignored.
    """
    try:
        data = build(root)
        if cache.read(env) == data:
            return False
        cache.write(data, env)
    except Exception:
        logger.debug("could not refresh the completion cache", exc_info=True)
        return False
    return True
