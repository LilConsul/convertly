"""Batch conversion: the plan types and the `--name` output template."""

import string
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from convertly_core.errors import InvalidOptionsError

if TYPE_CHECKING:
    from convertly_core.errors import ErrorDetail

type ExistingPolicy = Literal["fail", "overwrite", "skip", "update"]

_PLACEHOLDERS = frozenset({"stem", "ext", "source_ext", "n"})


@dataclass(frozen=True, slots=True)
class BatchInput:
    """One input file; `relative` is its folder under `out_dir` (None: directly in it)."""

    src: Path
    relative: Path | None


@dataclass(frozen=True, slots=True)
class Skipped:
    """Why an item is not converted: unsupported, same_format, exists, up_to_date, unknown_format."""

    code: str
    message: str


@dataclass(frozen=True, slots=True)
class Failed:
    """Why an item cannot be converted; `code` is the core error's code."""

    code: str
    message: str
    errors: tuple[ErrorDetail, ...] = ()


@dataclass(frozen=True, slots=True)
class BatchItem:
    """One planned conversion, or the reason it will not happen (`outcome`)."""

    src: Path
    source_format: str | None
    input_size: int | None
    converter: str | None
    options: dict[str, object]
    dropped: tuple[str, ...]
    output: Path | None
    replace: bool
    renamed_from: Path | None
    outcome: Skipped | Failed | None


@dataclass(frozen=True, slots=True)
class BatchPlan:
    """Every item of a batch, in order, for one target format."""

    target: str
    items: tuple[BatchItem, ...]

    @property
    def todo(self) -> tuple[int, ...]:
        """Indexes of the items that will be converted."""
        return tuple(i for i, item in enumerate(self.items) if item.outcome is None)


def render_name(template: str, *, src: Path, target_ext: str, n: int) -> str:
    """Fill a `--name` template for one input."""
    return template.format(
        stem=src.stem, ext=target_ext, source_ext=src.suffix.removeprefix("."), n=n
    )


def check_name_template(template: str) -> None:
    """Raise `InvalidOptionsError` for a template that cannot name files."""
    if (message := _template_problem(template)) is not None:
        raise InvalidOptionsError(
            message, errors=[{"loc": ("name",), "msg": message, "type": "value_error"}]
        )


def _field_problem(field: str, spec: str | None, conversion: str | None) -> str | None:
    if bool(spec) or bool(conversion):
        suffix = f"!{conversion}" if bool(conversion) else ""
        suffix += f":{spec}" if bool(spec) else ""
        return f"placeholders take no format spec or conversion: {{{field}{suffix}}}"
    if field not in _PLACEHOLDERS:
        allowed = ", ".join(f"{{{p}}}" for p in sorted(_PLACEHOLDERS))
        return f"name has unknown placeholder {{{field}}}; use {allowed}"
    return None


def _template_problem(template: str) -> str | None:
    if "/" in template or "\\" in template:
        return "name must be a file name, not a path"
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError as err:
        return f"name is not a valid template: {err}"
    for _, field, spec, conversion in parsed:
        if field is not None and (problem := _field_problem(field, spec, conversion)) is not None:
            return problem
    try:
        sample = render_name(template, src=Path("a.b"), target_ext="c", n=1)
    except (KeyError, IndexError, ValueError) as err:
        return f"name is not a valid template: {err}"
    if sample in {"", ".", ".."}:
        return "name must not be empty"
    return None
