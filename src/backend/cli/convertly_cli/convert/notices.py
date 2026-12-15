"""What a notification says when a conversion ends: for one file, a failure, a skip or a batch.

Only file names are shown, never whole paths. The wording follows the table in the design
(`docs/superpowers/specs/2026-12-15-cli-right-click-design.md`, "Notifications").
"""

from typing import TYPE_CHECKING

from convertly_cli.common.notify import Notice
from convertly_core.formats import FORMATS, normalize_format

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from convertly_core.engine import BatchPlan, ItemFinished


def _label(target: str) -> str:
    """The format's display label (`PNG`, `JPEG`); a name the registry does not know as typed."""
    try:
        return FORMATS[normalize_format(target)].label
    except ValueError, KeyError:
        return target.upper()


def _files(count: int) -> str:
    return f"{count} file{'' if count == 1 else 's'}"


def converted(output: Path, target: str) -> Notice:
    """One file converted."""
    return Notice(f"Converted to {_label(target)}", output.name)


def failed(name: str, message: str) -> Notice:
    """A failure, named after the file (or "N files") it concerns."""
    return Notice(f"Could not convert {name}", message, error=True)


def skipped(name: str, reason: str) -> Notice:
    """One file left alone."""
    return Notice("Nothing converted", f"{name}: {reason}")


def batch(finished: Sequence[ItemFinished], plan: BatchPlan) -> Notice:
    """How a batch ended, from its finished items in `plan`."""
    done = [e for e in finished if e.status == "converted"]
    errors = [_line(e, plan) for e in finished if e.status == "failed"]
    reasons = [_line(e, plan) for e in finished if e.status == "skipped"]
    skips = f", {len(reasons)} skipped" if reasons else ""
    label = _label(plan.target)
    if errors and done:
        title = f"{len(done)} of {len(plan.items)} files converted to {label}"
        return Notice(title, _first_of(errors) + skips, error=True)
    if errors:
        what = _first_name(finished, plan) if len(errors) == 1 else f"{len(errors)} files"
        return Notice(f"Could not convert {what}", _first_of(errors) + skips, error=True)
    if done:
        title = f"{_files(len(done))} converted to {label}"
        return Notice(title, _folder_of(done, plan) + skips)
    return Notice("Nothing converted", reasons[0] if reasons else "nothing to do")


def _line(event: ItemFinished, plan: BatchPlan) -> str:
    """`name: why` for a failed or skipped item."""
    return f"{plan.items[event.index].src.name}: {event.message or event.code}"


def _first_of(lines: Sequence[str]) -> str:
    more = len(lines) - 1
    return lines[0] if not more else f"{lines[0]}, and {more} more"


def _first_name(finished: Sequence[ItemFinished], plan: BatchPlan) -> str:
    return next(plan.items[e.index].src.name for e in finished if e.status == "failed")


def _folder_of(done: Sequence[ItemFinished], plan: BatchPlan) -> str:
    """The name of the folder the results are in, or "in several folders"."""
    folders = {(item.output or item.src).parent for item in (plan.items[e.index] for e in done)}
    if len(folders) != 1:
        return "in several folders"
    folder = next(iter(folders))
    return folder.name or str(folder)
