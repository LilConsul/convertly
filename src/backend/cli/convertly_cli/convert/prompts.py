"""Interactive questions (questionary): the target picker, the converter's option questions and the wizard.

This is the only module that imports questionary. Callers check `is_interactive()` first.
"""

import sys
from pathlib import Path
from typing import TYPE_CHECKING

import click
import questionary

from convertly_cli.convert import suggest
from convertly_cli.convert.options import converter_options
from convertly_core.errors import ConvertlyError
from convertly_core.formats import detect_format
from convertly_core.framework import catalog, registry

if TYPE_CHECKING:
    from collections.abc import Collection

    from convertly_core.framework.converter import Converter


def is_interactive() -> bool:
    """True when both stdin and stdout are terminals: the only time prompts are shown."""
    return bool(sys.stdin.isatty() and sys.stdout.isatty())


def _answer[T](value: T | None) -> T:
    """A prompt answer; None means Esc or Ctrl+C, which aborts the command (exit 130)."""
    if value is None:
        raise KeyboardInterrupt
    return value


def _target_choices(source: str) -> list[questionary.Choice]:
    """Targets of `source`: its own format first ("keep format"), then the rest, available first.

    Unavailable targets are shown disabled with their reason.
    """
    seen: set[str] = set()
    choices: list[questionary.Choice] = []
    targets = sorted(catalog.targets_for(source), key=lambda t: t.format != source)
    for target in targets:
        if target.format in seen:
            continue
        seen.add(target.format)
        title = (
            f"{target.format} ({suggest.KEEP_FORMAT})" if target.format == source else target.format
        )
        choices.append(questionary.Choice(title, value=target.format, disabled=target.reason))
    return choices


def pick_target(file_name: str, source: str) -> str:
    """Ask which format to convert `file_name` (format `source`) to."""
    question = questionary.select(
        f"Convert {file_name} ({source}) to:", choices=_target_choices(source)
    )
    return _answer(question.ask())


def _label(opt: click.Option) -> str:
    name = str(opt.name)
    return name if opt.help is None else f"{name} - {opt.help}"


def _check_text(opt: click.Option, text: str) -> bool | str:
    """Validator for a typed option value: empty keeps the default, otherwise it must convert."""
    if text == "":
        return True
    try:
        opt.type.convert(text, opt, None)
    except click.BadParameter as err:
        return err.format_message()
    return True


_KEEP = object()  # "leave the option alone": the answer is not sent to the command line
_KEEP_TITLE = "keep the default"


def _ask_text(opt: click.Option) -> object:
    default = "" if opt.default is None else str(opt.default)
    question = questionary.text(
        _label(opt), default=default, validate=lambda text: _check_text(opt, text)
    )
    text = _answer(question.ask())
    if text in ("", default):
        return _KEEP
    return opt.type.convert(text, opt, None)


def _ask_flag(opt: click.Option) -> object:
    if opt.default is not None:
        return _answer(questionary.confirm(_label(opt), default=bool(opt.default)).ask())
    # No default: a confirm would always answer something, so offer "keep" as well.
    choices = [
        questionary.Choice(_KEEP_TITLE, value=_KEEP),
        questionary.Choice("on", value=True),
        questionary.Choice("off", value=False),
    ]
    return _answer(questionary.select(_label(opt), choices=choices).ask())


def _ask_choice(opt: click.Option, values: list[str]) -> object:
    if opt.default is not None:
        question = questionary.select(_label(opt), choices=values, default=str(opt.default))
        return _answer(question.ask())
    choices = [questionary.Choice(_KEEP_TITLE, value=_KEEP)]
    choices += [questionary.Choice(value, value=value) for value in values]
    return _answer(questionary.select(_label(opt), choices=choices).ask())


def _ask_option(opt: click.Option) -> object:
    """One option's value (or _KEEP): a confirm or select for a flag, a select for choices, else text."""
    if opt.is_flag:
        return _ask_flag(opt)
    if isinstance(opt.type, click.Choice):
        return _ask_choice(opt, list(opt.type.choices))
    return _ask_text(opt)


def ask_options(cls: type[Converter]) -> dict[str, object]:
    """Ask whether to change the converter's options, then each one; only changed answers are returned."""
    options = converter_options(cls)
    if not options:
        return {}
    if not _answer(questionary.confirm("Change options?", default=False).ask()):
        return {}
    answers: dict[str, object] = {}
    for opt in options:
        name = opt.name or ""
        value = _ask_option(opt)
        if value is not _KEEP and value != opt.default:
            answers[name] = value
    return answers


def _option_argv(cls: type[Converter], values: dict[str, object]) -> list[str]:
    """The command-line words for the answered options, e.g. `--quality 80` or `--no-keep`."""
    argv: list[str] = []
    for opt in converter_options(cls):
        name = opt.name or ""
        if name not in values:
            continue
        value = values[name]
        if opt.is_flag:
            argv.append(opt.opts[0] if value else opt.secondary_opts[0])
        else:
            argv += [opt.opts[0], str(value)]
    return argv


def _valid_file(text: str) -> bool | str:
    path = Path(text)
    if not path.is_file():
        return f"{text} is not a file"
    try:
        source = detect_format(path)
    except ConvertlyError, OSError:
        return f"{text} is not a supported file"
    if not suggest.has_targets(source):
        return suggest.missing_target(path.name, source).message
    return True


def wizard(commands: Collection[str] = ()) -> list[str]:
    """Ask for a file, a target and options; return the equivalent command-line arguments.

    `commands` are the group's subcommand names: a file named like one gets `convert` in front.
    """
    file = _answer(questionary.path("File to convert:", validate=_valid_file).ask())
    path = Path(file)
    source = detect_format(path)
    target = pick_target(path.name, source)
    cls = registry.find(source, target)
    values = ask_options(cls)
    head = ["convert", file] if file in commands else [file]
    return [*head, "-t", target, *_option_argv(cls, values)]
