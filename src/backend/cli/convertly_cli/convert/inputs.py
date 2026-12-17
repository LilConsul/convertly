"""Expanding the input arguments (files, globs, folders) of a conversion."""

from pathlib import Path
from typing import TYPE_CHECKING

from convertly_core.engine import BatchInput

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

_GLOB_CHARS = frozenset("*?[")


class InputsError(Exception):
    """An argument cannot be expanded; the caller renders it as a usage failure."""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


def _is_glob(arg: str) -> bool:
    """A pattern: has glob characters and is not an existing path (a literal name wins)."""
    return any(char in _GLOB_CHARS for char in arg) and not Path(arg).exists()


def is_batch(files: Sequence[str], *, recursive: bool, literal: bool = False) -> bool:
    """Whether these arguments mean a batch rather than one conversion."""
    return (
        len(files) > 1
        or recursive
        or any((not literal and _is_glob(arg)) or Path(arg).is_dir() for arg in files)
    )


def _split_glob(pattern: str) -> tuple[Path, str]:
    """The leading path without glob characters, and the rest of the pattern."""
    parts = Path(pattern).parts
    fixed = 0
    while fixed < len(parts) and not _GLOB_CHARS & set(parts[fixed]):
        fixed += 1
    root = Path(*parts[:fixed]) if fixed else Path()
    return root, Path(*parts[fixed:]).as_posix()


def _walk(root: Path, pattern: str) -> Iterator[BatchInput]:
    """The visible files under `root` matching `pattern`, with their folder under `root`."""
    for path in root.glob(pattern):
        folder = path.relative_to(root).parent
        if path.is_file() and not any(
            part.startswith(".") for part in path.relative_to(root).parts
        ):
            yield BatchInput(path, folder if folder != Path() else None)


def _expand_arg(arg: str, *, recursive: bool, literal: bool) -> list[BatchInput]:
    """The files `arg` names: itself, or those found in a folder or by a glob."""
    path = Path(arg)
    if path.is_dir():
        if not recursive:
            raise InputsError(f"{arg} is a folder, not a file", "add -r to convert the files in it")
        return list(_walk(path, "**/*"))
    if literal or not _is_glob(arg):
        return [BatchInput(path, None)]
    root, rest = _split_glob(arg)
    found = list(_walk(root, rest))
    if not found:
        raise InputsError(f"no files match {arg}")
    return found


def _names_itself(arg: str, *, literal: bool) -> bool:
    """Whether `arg` names one file itself, rather than a folder or a glob."""
    return not Path(arg).is_dir() and (literal or not _is_glob(arg))


def expand(
    files: Sequence[str], *, recursive: bool, exclude: Path | None, literal: bool = False
) -> list[BatchInput]:
    """Every input file: literal paths first, then globs and folders; deduplicated and sorted.

    Files found in a folder or by a glob under `exclude` (the output folder) are left out; a file
    named on its own is kept wherever it is. With `literal`, no argument is a glob: a name such as
    `photo[1].jpg` stays that file's even when the file is gone.
    """
    skip = exclude.resolve() if exclude is not None else None
    unique: dict[Path, BatchInput] = {}
    for arg in files:
        itself = _names_itself(arg, literal=literal)
        for item in _expand_arg(arg, recursive=recursive, literal=literal):
            resolved = item.src.resolve()
            if not itself and skip is not None and (resolved == skip or skip in resolved.parents):
                continue
            unique.setdefault(resolved, item)
    return sorted(unique.values(), key=lambda item: str(item.src))
