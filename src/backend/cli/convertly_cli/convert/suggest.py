"""Smart errors: each mistake becomes a `Failure` that says what to type instead (spec 5.7)."""

import difflib
from pathlib import Path
from typing import TYPE_CHECKING

import click

from convertly_cli.common.exit_codes import CliCode
from convertly_cli.common.output import Failure
from convertly_cli.convert.options import converter_options
from convertly_core.errors import (
    ConvertlyError,
    ErrorCode,
    InvalidOptionsError,
    OutputExistsError,
    UnsupportedConversionError,
)
from convertly_core.framework import catalog, registry

if TYPE_CHECKING:
    from collections.abc import Iterable

    from convertly_core.framework.converter import Converter

_CUTOFF = 0.6
_SIMILAR = 3


def similar_files(path: Path, n: int = _SIMILAR) -> list[str]:
    """Files in `path`'s folder whose names are close to `path`'s name, best first.

    Paths are written with the folder as the user typed it, so `out/photo.jgp` gives `out/photo.jpg`.
    """
    folder = path.parent
    try:
        names = [entry.name for entry in folder.iterdir() if entry.is_file()]
    except OSError:
        return []
    close = difflib.get_close_matches(path.name, names, n=n, cutoff=_CUTOFF)
    return [str(folder / name) for name in close]


KEEP_FORMAT = "keep format"

_NAME_FLAG = "--name"
_NAME_HINT = """\
Give a name, and the extension is added: --name photo-small
Or build it from the input's name, in quotes: --name "{stem}-small"
  {stem}        the input's name without its extension
  {ext}         the target format's extension
  {source_ext}  the input's extension
  {n}           the file's number in a batch, from 1"""


def available_targets(source: str) -> list[str]:
    """Formats `source` converts to on this machine; `source` itself first (keep the format)."""
    targets = [t.format for t in catalog.targets_for(source) if t.available]
    ordered = sorted(dict.fromkeys(targets), key=lambda f: f != source)  # stable: rest keep order
    return ordered


def pickable_targets(source: str) -> list[str]:
    """`available_targets`, then those that work once their program is downloaded (`install`)."""
    from convertly_cli.install import installer  # only the pickers need it

    targets = available_targets(source)
    waiting = [
        t.format
        for t in catalog.targets_for(source)
        if t.installable is not None and installer.build_for_this_system(t.installable) is not None
    ]
    return list(dict.fromkeys([*targets, *waiting]))


def _labelled(source: str, targets: list[str]) -> list[str]:
    return [f"{t} ({KEEP_FORMAT})" if t == source else t for t in targets]


def has_targets(source: str) -> bool:
    """True when the picker and the wizard have a target to offer for `source`."""
    return bool(pickable_targets(source))


def can_become(file_name: str, source: str) -> str:
    """`photo.jpg (jpg) can become: jpg (keep format), bmp, gif, png, tiff`, what works here."""
    listed = ", ".join(_labelled(source, available_targets(source))) or "no format on this machine"
    return f"{file_name} ({source}) can become: {listed}"


def missing_file(shown: str) -> Failure:
    """The input does not exist: say so, with the files of its folder that look like it."""
    similar = similar_files(Path(shown))
    message = f"{shown} not found"
    if similar:
        message += f". Did you mean: {', '.join(similar)}?"
    return Failure(ErrorCode.INVALID_INPUT, message, [], similar, None)


def missing_target(file_name: str, source: str) -> Failure:
    """No target given: list what this file can become."""
    message = f"--to needs a format. {can_become(file_name, source)}"
    return Failure(CliCode.USAGE, message, [], available_targets(source), None)


def _unknown_format(
    err: UnsupportedConversionError, typed: str | None, file_name: str | None, source: str | None
) -> Failure:
    """An unknown format: the close matches, and what the file can become when its format is known.

    With no close match the suggestions are the file's targets, so `--json` callers get a list too.
    """
    message = "unknown format" if typed is None else f"unknown format '{typed}'"
    if err.suggestions:
        message += f". Did you mean: {', '.join(err.suggestions)}?"
    if source is None:
        return Failure(err.code, message, [], list(err.suggestions), None)
    suggestions = list(err.suggestions) or available_targets(source)
    return Failure(err.code, message, [], suggestions, can_become(file_name or source, source))


def failure_from(
    err: ConvertlyError,
    *,
    file_name: str | None,
    typed: str | None = None,
    source: str | None = None,
) -> Failure:
    """A core error as a `Failure`.

    `typed` is the format name the user typed, and `source` the input's detected format, if known.
    """
    match err:
        case UnsupportedConversionError(target=None):
            return _unknown_format(err, typed, file_name, source)
        case UnsupportedConversionError(source=str() as source):
            hint = can_become(file_name or source, source)
            return Failure(err.code, str(err), [], available_targets(source), hint)
        case InvalidOptionsError():
            about_name = any(e["loc"] == ("name",) for e in err.errors)
            hint = _NAME_HINT if about_name else None
            return Failure(err.code, str(err), list(err.errors), [], hint)
        case OutputExistsError():
            hint = "Pass --overwrite to replace it, or -o DIR to write it to another folder."
            return Failure(err.code, str(err), [], [], hint)
        case _:
            return Failure(err.code, str(err), [], [], None)


def _flags(cls: type[Converter] | None) -> list[str]:
    """Long option names of `cls`, or of every registered converter when `cls` is None."""
    classes = registry.classes() if cls is None else [cls]
    names = [
        name
        for c in classes
        for opt in converter_options(c)
        for name in (*opt.opts, *opt.secondary_opts)
        if name.startswith("--")
    ]
    return list(dict.fromkeys(names))


def _options_hint(cls: type[Converter]) -> str:
    labels = [
        "/".join((opt.opts[0], *opt.secondary_opts)) for opt in converter_options(cls) if opt.opts
    ]
    return f"Options for {cls.name}: {', '.join(labels) or 'none'}"


def unknown_option(cls: type[Converter] | None, typed: str, extra: Iterable[str] = ()) -> Failure:
    """An option the converter `cls` (or, when None, no converter) does not take.

    `extra` adds flags the converter does not own (the group's `--version`) to the candidates.
    The message is core's `unknown_option_message` (Click's wording, shared with the API's
    batches); the hint lists the valid options.
    """
    candidates = list(dict.fromkeys([*_flags(cls), *extra]))
    possible = catalog.suggest_option(typed, candidates, n=_SIMILAR)
    message = catalog.unknown_option_message(typed, possible)
    hint = None if cls is None else _options_hint(cls)
    return Failure(CliCode.USAGE, message, [], possible, hint)


def from_click(err: click.UsageError, cls: type[Converter] | None) -> Failure:
    """A Click usage error as a `Failure`: Click's own text, plus how to get help."""
    lines: list[str] = []
    if isinstance(err, click.NoSuchOption) and cls is not None:
        lines.append(_options_hint(cls))
    if isinstance(err, click.BadOptionUsage) and err.option_name == _NAME_FLAG:
        lines.append(_NAME_HINT)
    if err.ctx is not None:
        lines.append(f"Try '{err.ctx.command_path} {err.ctx.help_option_names[0]}' for help.")
    possible = list(err.possibilities or []) if isinstance(err, click.NoSuchOption) else []
    return Failure(CliCode.USAGE, err.format_message(), [], possible, "\n".join(lines) or None)
