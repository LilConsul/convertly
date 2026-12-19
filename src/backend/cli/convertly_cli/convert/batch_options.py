"""Converter options for a batch: the typed options, parsed for each converter that has them."""

from typing import TYPE_CHECKING

import click

from convertly_cli.common.exit_codes import CliCode
from convertly_cli.common.output import Failure
from convertly_cli.convert import suggest
from convertly_cli.convert.command import _flag_names, _flag_of, _is_option_like, _parsed_options
from convertly_cli.convert.options import converter_options

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from convertly_core.framework.converter import Converter


def _groups(args: Sequence[str], value_flags: frozenset[str]) -> list[list[str]]:
    """`args` cut into options, each with its value: `--quality 80 --no-x` -> two groups.

    A word that is no option is a group of its own, so it is reported rather than skipped.
    """
    groups: list[list[str]] = []
    i = 0
    while i < len(args):
        group = [args[i]]
        i += 1
        if "=" not in group[0] and _flag_of(group[0]) in value_flags and i < len(args):
            group.append(args[i])
            i += 1
        groups.append(group)
    return groups


def _unknown(arg: str, every: frozenset[str]) -> Failure | None:
    """Why `arg` fits no converter of the batch, or None when one has it."""
    if not _is_option_like(arg):
        return Failure(CliCode.USAGE, f"Got unexpected extra argument ({arg})", [], [], None)
    flag = _flag_of(arg)
    return None if flag in every else suggest.unknown_option(None, flag, sorted(every))


def _parse_group(
    group: Sequence[str], classes: Sequence[type[Converter]], result: dict[str, dict[str, object]]
) -> Failure | None:
    """Add one option to the options of each class in `classes`, all of which have it.

    A class that rejects the value goes without it; when every one rejects it, the first
    class's error is returned.
    """
    errors: list[Failure] = []
    for cls in classes:
        try:
            result[cls.name].update(_parsed_options(group, cls))
        except click.UsageError as err:
            errors.append(suggest.from_click(err, cls))
    return errors[0] if len(errors) == len(classes) else None


def options_by_converter(
    args: Sequence[str], classes: Collection[type[Converter]]
) -> dict[str, dict[str, object]] | Failure:
    """The options in `args` for each converter in `classes`, keyed by `Converter.name`.

    An option no class has is a usage error with "did you mean". Each class parses the options
    it has with its own types; a value one class rejects is dropped for that class, and is an
    error only when every class that has the option rejects it.
    """
    options = {cls: converter_options(cls) for cls in classes}
    flags = {cls: _flag_names(opts) for cls, opts in options.items()}
    every = frozenset[str]().union(*flags.values())
    value_flags = frozenset(
        name for opts in options.values() for o in opts if not o.is_flag for name in o.opts
    )
    groups = _groups(args, value_flags)
    for group in groups:
        if (unknown := _unknown(group[0], every)) is not None:
            return unknown
    result: dict[str, dict[str, object]] = {cls.name: {} for cls in classes}
    for group in groups:
        flag = _flag_of(group[0])
        having = [cls for cls in classes if flag in flags[cls]]
        if (rejected := _parse_group(group, having, result)) is not None:
            return rejected
    return result
