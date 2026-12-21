"""Interactive questions (questionary): the target picker, the converter's option questions and the wizard.

This is the only module that imports questionary. Callers check `is_interactive()` first.
"""

import os
import sys
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

import click
import questionary
from pydantic import SecretStr, ValidationError
from rich_click import RichHelpConfiguration

from convertly_cli.common.output import human_size
from convertly_cli.convert import suggest
from convertly_cli.convert.options import converter_options
from convertly_core.errors import ConvertlyError
from convertly_core.formats import FORMATS, detect_format
from convertly_core.framework import catalog, registry

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

    from convertly_core.framework.converter import Converter


def is_interactive() -> bool:
    """True when both stdin and stdout are terminals: the only time prompts are shown."""
    return bool(sys.stdin.isatty() and sys.stdout.isatty())


def _answer[T](value: T | None) -> T:
    """A prompt answer; None means Esc or Ctrl+C, which aborts the command (exit 130)."""
    if value is None:
        raise KeyboardInterrupt
    return value


def confirm(question: str) -> bool:
    """A yes/no question; Enter means yes."""
    return _answer(questionary.confirm(question, default=True).ask())


def pdf_password(path: Path) -> SecretStr:
    """Ask for the password of the PDF that could not be opened."""
    return SecretStr(_answer(questionary.password(f"Password for {path.name}:").ask()))


def _target_choices(source: str, only: Collection[str] | None = None) -> list[questionary.Choice]:
    """Targets of `source`: its own format first ("keep format"), then the rest, available first.

    Unavailable targets are shown disabled with their reason, unless a download makes them work.
    With `only`, other targets are left out.
    """
    from convertly_cli.install import installer

    seen: set[str] = set()
    choices: list[questionary.Choice] = []
    targets = sorted(catalog.targets_for(source), key=lambda t: t.format != source)
    for target in targets:
        if target.format in seen or (only is not None and target.format not in only):
            continue
        seen.add(target.format)
        notes = [suggest.KEEP_FORMAT] if target.format == source else []
        reason = target.reason
        if (
            target.installable is not None
            and (build := installer.build_for_this_system(target.installable)) is not None
        ):
            size = installer.download_size(build)
            notes.append(f"needs {target.installable}, {size} download")
            reason = None
        title = f"{target.format} ({', '.join(notes)})" if notes else target.format
        choices.append(questionary.Choice(title, value=target.format, disabled=reason))
    return choices


def pick_target(file_name: str, source: str, only: Collection[str] | None = None) -> str:
    """Ask which format to convert `file_name` (format `source`) to, out of `only` if given."""
    question = questionary.select(
        f"Convert {file_name} ({source}) to:", choices=_target_choices(source, only)
    )
    return _answer(question.ask())


def pick_batch_target(counts: Mapping[str, int], total: int) -> str:
    """Ask which format to convert a batch of `total` files to; `counts` says how many can become each.

    The formats most files can become come first (`webp: 47 of 50 files`).
    """
    ranked = sorted(counts.items(), key=lambda pair: -pair[1])
    choices = [
        questionary.Choice(f"{fmt}: {count} of {total} files", value=fmt) for fmt, count in ranked
    ]
    return _answer(questionary.select(f"Convert {total} files to:", choices=choices).ask())


def _label(opt: click.Option) -> str:
    name = str(opt.name)
    return name if opt.help is None else f"{name} - {opt.help}"


type _Check = Callable[[str, str], str | None]


def _no_check(_name: str, _text: str) -> str | None:
    return None


def _option_check(cls: type[Converter], target: str | None) -> _Check:
    """A check of one typed option value by the converter itself: None when valid, else why not.

    It catches what Click's type cannot see, such as `--resize abc`, while the question is open.
    """

    def check(name: str, text: str) -> str | None:
        context = {} if target is None else {"target": target}
        try:
            cls.model_validate_strings({name: text}, context=context)
        except ValidationError as err:
            message = str(err.errors()[0]["msg"])
            return message.removeprefix("Value error, ")
        return None

    return check


def _check_text(opt: click.Option, text: str, check: _Check = _no_check) -> bool | str:
    """Validator for a typed option value: empty keeps the default, otherwise it must convert."""
    if text == "":
        return True
    try:
        opt.type.convert(text, opt, None)
    except click.BadParameter as err:
        return err.format_message()
    return check(opt.name or "", text) or True


_KEEP = object()  # "leave the option alone": the answer is not sent to the command line
_KEEP_TITLE = "keep the default"


def _ask_text(opt: click.Option, check: _Check = _no_check) -> object:
    default = "" if opt.default is None else str(opt.default)
    question = questionary.text(
        _label(opt), default=default, validate=lambda text: _check_text(opt, text, check)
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


def _ask_option(opt: click.Option, check: _Check = _no_check) -> object:
    """One option's value (or _KEEP): a confirm or select for a flag, a select for choices, else text."""
    if opt.is_flag:
        return _ask_flag(opt)
    if isinstance(opt.type, click.Choice):
        return _ask_choice(opt, list(opt.type.choices))
    return _ask_text(opt, check)


def ask_options(cls: type[Converter], target: str | None = None) -> dict[str, object]:
    """Ask whether to change the converter's options, then each one; only changed answers are returned.

    With a `target`, options that do nothing for it (such as `quality` for png) are not asked.
    """
    options = [
        o for o in converter_options(cls) if target is None or cls.applies(o.name or "", target)
    ]
    if not options:
        return {}
    if not _answer(questionary.confirm("Change options?", default=False).ask()):
        return {}
    check = _option_check(cls, target)
    answers: dict[str, object] = {}
    for opt in options:
        name = opt.name or ""
        value = _ask_option(opt, check)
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


_UP = ".."
_TYPE_PATH = "type a path"  # the browser's last entry: ask for a path instead
_TITLE_WIDTH = 40  # longer file names push the format and size further right, not wrapped


class _Title(list[tuple[str, str]]):
    """A coloured choice title (prompt_toolkit text) that type-to-filter can still match.

    questionary's search filter calls `title.lower()`, which a plain list lacks: this one
    answers with the entry's name, so typing filters by name only.
    """

    def __init__(self, name: str, parts: list[tuple[str, str]]) -> None:
        super().__init__(parts)
        self.name = name

    def lower(self) -> str:
        return self.name.lower()


def _prompt_style(rich_style: str) -> str:
    """A rich style ("bold cyan", "dim") in prompt_toolkit's spelling ("bold fg:ansicyan")."""
    words: list[str] = []
    for word in rich_style.split():
        match word:
            case "bold" | "italic" | "underline":
                words.append(word)
            case "dim":
                words.append("fg:ansibrightblack")
            case colour:
                words.append(f"fg:ansi{colour.replace('_', '')}")
    return " ".join(words)


@cache
def _browser_style() -> questionary.Style:
    """The browser's colours, from the `--help` theme: folders like options, the path like usage."""
    config = RichHelpConfiguration.load_from_globals()
    config.apply_theme(force_default=True)
    return questionary.Style(
        [
            ("folder", _prompt_style(str(config.style_option))),
            ("meta", _prompt_style(str(config.style_helptext))),
            ("instruction", _prompt_style(str(config.style_usage))),
        ]
    )


def _readable_formats() -> dict[str, str]:
    """Extension -> format, for formats with a target here: the files the browser lists."""
    return {
        ext: name
        for name, fmt in FORMATS.items()
        if suggest.has_targets(name)
        for ext in fmt.extensions
    }


def _listing(folder: Path) -> tuple[list[Path], list[tuple[Path, str, int]]]:
    """The folder's subfolders (by name) and readable files (newest first), without dot-entries."""
    formats = _readable_formats()
    dirs: list[Path] = []
    files: list[tuple[Path, str, int, float]] = []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return [], []
    for entry in entries:
        fmt = formats.get(entry.suffix.lower())
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_dir():
                dirs.append(entry)
            elif fmt is not None and entry.is_file():
                stat = entry.stat()
                files.append((entry, fmt, stat.st_size, stat.st_mtime))
        except OSError:
            continue
    dirs.sort(key=lambda d: d.name.casefold())
    files.sort(key=lambda f: f[3], reverse=True)
    return dirs, [(path, fmt, size) for path, fmt, size, _ in files]


def _browse_choices(folder: Path) -> list[questionary.Choice]:
    """`..`, the subfolders, the readable files with format and size, then "Type a path..."."""
    dirs, files = _listing(folder)
    choices: list[questionary.Choice] = []
    if folder.parent != folder:
        choices.append(questionary.Choice(_Title(_UP, [("class:meta", "\u2191 ..")]), value=_UP))
    choices += [
        questionary.Choice(_Title(d.name, [("class:folder", f"{d.name}{os.sep}")]), value=d)
        for d in dirs
    ]
    width = min(max((len(f.name) for f, _, _ in files), default=0), _TITLE_WIDTH)
    for path, fmt, size in files:
        parts = [
            ("", f"{path.name.ljust(width)}  "),
            ("class:meta", f"{fmt} \u00b7 {human_size(size)}"),
        ]
        choices.append(questionary.Choice(_Title(path.name, parts), value=path))
    title = _Title(_TYPE_PATH, [("class:meta", "Type a path...")])
    choices.append(questionary.Choice(title, value=_TYPE_PATH))
    return choices


def _browse(folder: Path) -> object:
    question = questionary.select(
        "File to convert:",
        choices=_browse_choices(folder),
        instruction=f"{folder}  (type to filter)",
        use_search_filter=True,
        use_jk_keys=False,
        style=_browser_style(),
    )
    # Each step through the folders would leave its own "File to convert:" line behind: erase
    # them all, and `pick_file` prints the one answer that counts.
    question.application.erase_when_done = True
    return _answer(question.ask())


def _echo_answer(question: str, answer: str) -> None:
    """The line questionary leaves after an answer, for a question erased when done."""
    qmark = click.style("?", fg=(95, 129, 157))  # questionary's default colours
    click.echo(
        f"{qmark} {click.style(question, bold=True)} {click.style(answer, fg=(255, 157, 0))}"
    )


def pick_file(start: Path | None = None) -> Path:
    """Browse for the file to convert, from `start` (the current folder by default).

    Enter opens a folder or picks a file, `..` goes up, typing filters the list, and the last
    entry asks for a path instead. A file that cannot be converted is reported, then asked again.
    """
    folder = (start or Path.cwd()).absolute()
    while True:
        match _browse(folder):
            case Path() as entry if entry.is_dir():
                folder = entry
                continue
            case Path() as entry:
                path = entry
            case str() as up if up == _UP:
                folder = folder.parent
                continue
            case _:
                typed = questionary.path("Path:", validate=_valid_file).ask()
                return Path(_answer(typed))
        if (problem := _valid_file(str(path))) is True:
            _echo_answer("File to convert:", _shown(path))
            return path
        click.echo(str(problem), err=True)


def _shown(path: Path) -> str:
    """The file as the command line should name it: relative to the current folder if inside it."""
    try:
        return str(path.relative_to(Path.cwd().absolute()))
    except ValueError:
        return str(path)


def wizard(commands: Collection[str] = ()) -> list[str]:
    """Ask for a file, a target and options; return the equivalent command-line arguments.

    `commands` are the group's subcommand names: a file named like one gets `convert` in front.
    """
    path = pick_file()
    file = _shown(path)
    source = detect_format(path)
    target = pick_target(path.name, source)
    cls = registry.find(source, target)
    values = ask_options(cls, target)
    head = ["convert", file] if file in commands else [file]
    return [*head, "-t", target, *_option_argv(cls, values)]
