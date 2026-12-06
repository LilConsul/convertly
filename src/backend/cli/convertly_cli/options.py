"""Converter options as Click options, generated from each converter's JSON schema (spec 5.5)."""

from typing import TYPE_CHECKING, Any

import click
import rich_click
from click.core import ParameterSource

from convertly_core.framework import registry
from convertly_core.framework.options import kebab

if TYPE_CHECKING:
    from convertly_core.framework.converter import Converter

RESERVED: frozenset[str] = frozenset(
    {
        "to",
        "output-dir",
        "overwrite",
        "dry-run",
        "open",
        "reveal",
        "keep-times",
        "quiet",
        "verbose",
        "json",
        "log-file",
        "no-color",
        "help",
    }
)

_BOUNDS = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum")


def converter_options(cls: type[Converter]) -> list[click.Option]:
    """One Click option per converter field, named after the field (snake_case).

    The options share a help panel titled after the converter, e.g. "Image options".
    """
    schema = cls.model_json_schema(by_alias=False)
    panel = f"{cls.name.capitalize()} options"
    return [_option(name, prop, panel) for name, prop in schema.get("properties", {}).items()]


def takes_value(flag: str) -> bool | None:
    """Whether `flag` takes a value, over every registered converter's options.

    True for `--x` taking a value, False for a flag (`--x` or `--no-x`), None if no converter has it.
    """
    for cls in registry.classes():
        for opt in converter_options(cls):
            if flag in (*opt.opts, *opt.secondary_opts):
                return not opt.is_flag
    return None


def user_set(ctx: click.Context, cls: type[Converter]) -> dict[str, object]:
    """Values of the converter's options the user typed (or the wizard asked for)."""
    given = {ParameterSource.COMMANDLINE, ParameterSource.PROMPT}
    values: dict[str, object] = {}
    for opt in converter_options(cls):
        name = opt.name
        if name and name in ctx.params and ctx.get_parameter_source(name) in given:
            values[name] = ctx.params[name]
    return values


def _option(name: str, prop: dict[str, Any], panel: str) -> click.Option:
    schema = _resolve(prop)
    has_default = "default" in prop
    default = prop.get("default")
    help_text = prop.get("description")
    flag = kebab(name)
    if schema.get("type") == "boolean":
        return rich_click.RichOption(
            [f"--{flag}/--no-{flag}", name],
            is_flag=True,
            default=default,
            show_default=has_default,
            help=help_text,
            panel=panel,
        )
    return rich_click.RichOption(
        [f"--{flag}", name],
        type=_click_type(schema),
        default=default,
        show_default=has_default,
        help=help_text,
        panel=panel,
    )


def _resolve(prop: dict[str, Any]) -> dict[str, Any]:
    """Unwrap an Optional (`anyOf` with null) to its non-null branch."""
    if "anyOf" not in prop:
        return prop
    branches = [b for b in prop["anyOf"] if b != {"type": "null"}]
    return branches[0] if len(branches) == 1 else {}


def _click_type(schema: dict[str, Any]) -> click.ParamType[object]:
    """Click type for a resolved schema; anything not listed in spec 5.5 is validated by core."""
    if "enum" in schema:
        return click.Choice(schema["enum"])
    bounded = any(key in schema for key in _BOUNDS)
    low, high, low_open, high_open = _range(schema)
    match schema.get("type"):
        case "integer" if bounded:
            ints = (None if low is None else int(low), None if high is None else int(high))
            return click.IntRange(*ints, min_open=low_open, max_open=high_open)
        case "integer":
            return click.INT
        case "number" if bounded:
            return click.FloatRange(low, high, min_open=low_open, max_open=high_open)
        case "number":
            return click.FLOAT
        case _:
            return click.STRING


def _range(schema: dict[str, Any]) -> tuple[float | None, float | None, bool, bool]:
    """Bounds from a schema. Exclusive bounds (`gt`/`lt`) become open ends of the range."""
    low_open = "minimum" not in schema and "exclusiveMinimum" in schema
    high_open = "maximum" not in schema and "exclusiveMaximum" in schema
    low = _number(schema.get("minimum", schema.get("exclusiveMinimum")))
    high = _number(schema.get("maximum", schema.get("exclusiveMaximum")))
    return low, high, low_open, high_open


def _number(value: object) -> float | None:
    """A JSON-schema bound; a missing or non-numeric value means no bound."""
    return float(value) if isinstance(value, int | float) else None
