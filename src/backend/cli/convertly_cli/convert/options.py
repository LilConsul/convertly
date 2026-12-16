"""Converter options as Click options, generated from each converter's JSON schema (spec 5.5)."""

import re
from typing import TYPE_CHECKING, Any

import click
import rich_click
from click.core import ParameterSource

from convertly_core.framework import registry
from convertly_core.framework.options import DIMS_PATTERN, DIMS_SEPARATORS, kebab

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_core.framework.converter import Converter

_BOUNDS = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum")


def converter_options(cls: type[Converter]) -> list[click.Option]:
    """One Click option per converter field, named after the field (snake_case).

    The options share a help panel titled with the converter's label, e.g. "Image options".
    """
    schema = cls.model_json_schema(by_alias=False)
    panel = f"{cls.display_label()} options"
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


def redact_secret_args(args: Sequence[str]) -> list[str]:
    """Mask secret option values in a command displayed as a hint."""
    flags = {
        flag
        for cls in registry.classes()
        for opt in converter_options(cls)
        if opt.hide_input
        for flag in opt.opts
    }
    words = iter(args)
    safe: list[str] = []
    for word in words:
        flag, eq, _ = word.partition("=")
        if flag in flags and eq:
            safe.append(f"{flag}=**********")
        else:
            safe.append(word)
            if flag in flags and next(words, None) is not None:
                safe.append("**********")
            elif word == "--":
                safe.extend(words)
                break
    return safe


def dimension_flags() -> frozenset[str]:
    """The flags of every registered converter's dimension options, e.g. `--resize`."""
    flags: set[str] = set()
    for cls in registry.classes():
        props = cls.model_json_schema(by_alias=False).get("properties", {})
        for name, prop in props.items():
            if _resolve(prop).get("pattern") == DIMS_PATTERN:
                flags.add(f"--{kebab(name)}")
    return frozenset(flags)


_ONE_NUMBER = re.compile(rf"^\s*\d+\s*[{re.escape(DIMS_SEPARATORS)}]?\s*$")
_REST = re.compile(rf"^[{re.escape(DIMS_SEPARATORS)}]?\d*$")


def _joins(value: str, word: str) -> bool:
    """Whether `word` is the rest of dimensions the shell split off `value` ("800," + "100")."""
    if not word or not _ONE_NUMBER.match(value) or not _REST.match(word):
        return False
    ends_open = value.rstrip()[-1] in DIMS_SEPARATORS
    return ends_open or word[0] in DIMS_SEPARATORS or word.isdigit()


def join_dimensions(args: Sequence[str]) -> list[str]:
    """Put dimensions the shell split back together: `--resize 800, 100` -> `--resize "800, 100"`.

    Only the value of a dimension option (see `dimension_flags`) takes the following words, and
    only while they complete it: one more number, with a separator before it if none ended the value.
    """
    flags = dimension_flags()
    out: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        flag, eq, attached = arg.partition("=")
        if flag not in flags:
            out.append(arg)
            continue
        if eq:
            value = attached
        elif i < len(args):
            value = args[i]
            i += 1
        else:
            out.append(arg)
            continue
        while i < len(args) and _joins(value, args[i]):
            value = f"{value} {args[i]}"
            i += 1
        out += [flag, value]
    return out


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
        hide_input=schema.get("format") == "password",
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
