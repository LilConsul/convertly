"""What a notification says when a conversion starts, and when it ends.

It ends for one file, with a failure, a skip or a batch.

Only file names are shown, never whole paths. The wording follows the table in the design
(`docs/superpowers/specs/2026-12-15-cli-right-click-design.md`, "Notifications").
"""

import re
from dataclasses import replace
from typing import TYPE_CHECKING

from convertly_cli.common.notify import Notice
from convertly_core.formats import FORMATS, normalize_format

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from pathlib import Path, PurePath

    from convertly_core.engine import BatchPlan, ItemFinished

_SEPARATORS = r"[\\/]+"  # either kind, and doubled as in the repr of a Windows path


def _label(target: str) -> str:
    """The format's display label (`PNG`, `JPEG`); a name the registry does not know as typed."""
    try:
        return FORMATS[normalize_format(target)].label
    except ValueError, KeyError:
        return target.upper()


def _files(count: int) -> str:
    return f"{count} file{'' if count == 1 else 's'}"


def starting(sources: Sequence[PurePath], target: str, folders: Iterable[Path]) -> Notice:
    """A run about to convert `sources`; `folders` are where the results go."""
    what = sources[0].name if len(sources) == 1 else _files(len(sources))
    return Notice(f"Converting {what} to {_label(target)}", _folder_name(folders))


def converted(output: Path, target: str) -> Notice:
    """One file converted."""
    return Notice(f"Converted to {_label(target)}", output.name)


def failed(name: str, message: str, folders: Iterable[PurePath] = ()) -> Notice:
    """A failure, named after the file (or "N files") it concerns.

    `folders` are those whose files `message` may name; only the file names are shown.
    """
    return Notice(f"Could not convert {name}", _without_folders(message, folders), error=True)


def skipped(name: str, reason: str) -> Notice:
    """One file left alone."""
    return Notice("Nothing converted", f"{name}: {reason}")


def batch(finished: Sequence[ItemFinished], plan: BatchPlan) -> Notice:
    """How a batch ended, from its finished items in `plan`."""
    done = [e for e in finished if e.status == "converted"]
    errors = [e for e in finished if e.status == "failed"]
    reasons = [e for e in finished if e.status == "skipped"]
    skips = f", {len(reasons)} skipped" if reasons else ""
    label = _label(plan.target)
    if errors and done:
        title = f"{len(done)} of {len(plan.items)} files converted to {label}"
        return Notice(title, _first_of(errors, plan) + skips, error=True)
    if errors:
        first = plan.items[errors[0].index].src.name
        what = first if len(errors) == 1 else f"{len(errors)} files"
        return Notice(f"Could not convert {what}", _first_of(errors, plan) + skips, error=True)
    if done:
        title = f"{_files(len(done))} converted to {label}"
        return Notice(title, _folder_of(done, plan) + skips)
    return Notice("Nothing converted", _line(reasons[0], plan) if reasons else "nothing to do")


def with_kept(notice: Notice, kept: Sequence[tuple[Path, Path]]) -> Notice:
    """`notice`, adding which output was kept under another name because its own was taken."""
    if not kept:
        return notice
    (wanted, actual), more = kept[0], len(kept) - 1
    note = f"{wanted.name} was taken, kept as {actual.name}"
    return replace(notice, body=f"{notice.body}; {note}{f', and {more} more' if more else ''}")


def _line(event: ItemFinished, plan: BatchPlan) -> str:
    """`name: why` for a failed or skipped item."""
    item = plan.items[event.index]
    folders = [path.parent for path in (item.src, item.output) if path is not None]
    return f"{item.src.name}: {_without_folders(event.message or str(event.code), folders)}"


def _first_of(events: Sequence[ItemFinished], plan: BatchPlan) -> str:
    line, more = _line(events[0], plan), len(events) - 1
    return line if not more else f"{line}, and {more} more"


def _without_folders(message: str, folders: Iterable[PurePath]) -> str:
    """`message` with every path into one of `folders` cut to what follows the folder.

    A toast shows about two lines, which a full path fills before the reason is said.
    """
    deepest_first = sorted({str(folder) for folder in folders}, key=len, reverse=True)
    if not deepest_first:
        return message
    paths = "|".join(
        _SEPARATORS.join(map(re.escape, re.split(_SEPARATORS, folder.rstrip("\\/"))))
        for folder in deepest_first
    )
    # Only where a path starts: `pics` is not the folder in `/my/pics/a.png`.
    start = rf"(?<![\w.:\\/-])(?:\.{_SEPARATORS})?"
    return re.sub(rf"{start}(?:{paths}){_SEPARATORS}", "", message)


def _folder_of(done: Sequence[ItemFinished], plan: BatchPlan) -> str:
    """The name of the folder the results are in, or "in several folders"."""
    return _folder_name(
        (item.output or item.src).parent for item in (plan.items[e.index] for e in done)
    )


def _folder_name(folders: Iterable[Path]) -> str:
    """The name of the one folder in `folders`, or "in several folders"."""
    unique = {folder.absolute() for folder in folders}
    if len(unique) != 1:
        return "in several folders"
    folder = next(iter(unique))
    return folder.name or str(folder)
