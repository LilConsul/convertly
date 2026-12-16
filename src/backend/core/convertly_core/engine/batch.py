"""Batch conversion: the plan types, the `--name` output template and `plan_batch`."""

import string
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from convertly_core.core_settings import core_settings
from convertly_core.engine.conversion import (
    _build,
    _check_requirements,
    _dump_options,
    _Request,
    _secret_options,
)
from convertly_core.errors import (
    InputTooLargeError,
    InvalidInputError,
    InvalidOptionsError,
    MissingToolError,
    OutputExistsError,
    UnsupportedConversionError,
)
from convertly_core.formats import FORMATS, detect_format, normalize_format
from convertly_core.framework import catalog, registry

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from pydantic import SecretStr

    from convertly_core.errors import ErrorDetail
    from convertly_core.framework import Converter

type ExistingPolicy = Literal["fail", "overwrite", "skip", "update"]

_PLACEHOLDERS = frozenset({"stem", "ext", "source_ext", "n"})


@dataclass(frozen=True, slots=True)
class BatchInput:
    """One input file; `relative` is its folder under `out_dir` (None: directly in it)."""

    src: Path
    relative: Path | None


@dataclass(frozen=True, slots=True)
class Skipped:
    """Why an item is not converted: unsupported, same_format, exists, up_to_date, unknown_format.

    `same_format` is never used for an `in_place` plan, which re-encodes such a file instead.
    """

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
    in_place: bool = False  # --replace: the original goes to the trash once this is converted
    secrets: dict[str, SecretStr] = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class BatchPlan:
    """Every item of a batch, in order, for one target format."""

    target: str
    items: tuple[BatchItem, ...]
    in_place: bool = False

    @property
    def todo(self) -> tuple[int, ...]:
        """Indexes of the items that will be converted."""
        return tuple(i for i, item in enumerate(self.items) if item.outcome is None)


def render_name(template: str, *, src: Path, target_ext: str, n: int) -> str:
    """Fill a `--name` template for one input.

    A template with no dot names no extension, so the target's is added: `{n}_{stem}` gives
    `1_photo.jpg`, not a file `1_photo` that nothing opens.
    """
    if template and "." not in template:
        template += ".{ext}"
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
    for _, field_name, spec, conversion in parsed:
        if (
            field_name is not None
            and (problem := _field_problem(field_name, spec, conversion)) is not None
        ):
            return problem
    try:
        sample = render_name(template, src=Path("a.b"), target_ext="c", n=1)
    except (KeyError, IndexError, ValueError) as err:
        return f"name is not a valid template: {err}"
    if sample in {"", ".", ".."}:
        return "name must not be empty"
    return None


def plan_batch(  # noqa: PLR0913 - public API; everything after `options` is keyword-only
    inputs: Sequence[BatchInput],
    target: str,
    options: Mapping[str, Mapping[str, object]],
    *,
    out_dir: Path | None = None,
    name: str | None = None,
    existing: ExistingPolicy = "fail",
    in_place: bool = False,
) -> BatchPlan:
    """Plan converting every input to `target`, without converting anything.

    `options` maps a converter name to the typed options the user gave for it. Inputs are
    planned in the order of `str(src)`. A file that cannot or need not be converted is recorded
    on its item (`Skipped` or `Failed`), never raised.

    `in_place` (`--replace`) plans each original to be replaced: a file already in `target` is
    re-encoded rather than skipped, and its output is the file itself. The caller writes it
    elsewhere first and moves the original out of the way; core never removes an input.

    Raises:
        UnsupportedConversionError: `target` is not a known format.
        InvalidOptionsError: `name` cannot name files, or every converter that has an option
            rejects its value.
    """
    if name is not None:
        check_name_template(name)
    target = _target_format(target)
    ordered = sorted(inputs, key=lambda i: str(i.src))
    classes: dict[str, tuple[type[Converter], str]] = {}
    items = [_classify(i.src, target, classes, in_place=in_place) for i in ordered]
    fits = _fit_options(classes, target, options)
    items = [
        item if item.outcome is not None or item.converter is None else _with_fit(item, fits)
        for item in items
    ]
    items = _name_outputs(items, ordered, target, out_dir=out_dir, name=name, in_place=in_place)
    planned = (_apply_existing(item, existing) for item in items)
    return BatchPlan(
        target,
        tuple(
            replace(item, in_place=True) if in_place and item.outcome is None else item
            for item in planned
        ),
        in_place=in_place,
    )


def _target_format(target: str) -> str:
    try:
        return normalize_format(target)
    except ValueError:
        failure = UnsupportedConversionError(
            f"Unknown target format {target}", suggestions=tuple(catalog.suggest_format(target))
        )
    raise failure


def _item(
    src: Path,
    size: int | None,
    outcome: Skipped | Failed | None,
    *,
    source: str | None = None,
    converter: str | None = None,
) -> BatchItem:
    """An item before its options and output are planned."""
    return BatchItem(
        src=src,
        source_format=source,
        input_size=size,
        converter=converter,
        options={},
        dropped=(),
        output=None,
        replace=False,
        renamed_from=None,
        outcome=outcome,
    )


def _known_suffix(src: Path) -> bool:
    suffix = src.suffix.casefold()
    return any(suffix in fmt.extensions for fmt in FORMATS.values())


def _read(src: Path) -> tuple[int | None, str | Skipped | Failed]:
    """The size and format of `src`, or why it cannot be planned."""
    try:
        size = src.stat().st_size
    except OSError as exc:
        return None, _unreadable(src, exc)
    limit = core_settings.max_input_size
    if size > limit:
        message = f"{src.name} is {size} bytes; the limit is {limit} bytes"
        return size, Failed(InputTooLargeError.code, message)
    try:
        return size, detect_format(src)
    except OSError as exc:
        return size, _unreadable(src, exc)
    except InvalidInputError as exc:
        if size > 0 and not _known_suffix(src):
            return size, Skipped("unknown_format", f"{src.name} is not a format convertly knows")
        return size, Failed(exc.code, str(exc))


def _unreadable(src: Path, exc: OSError) -> Failed:
    return Failed(InvalidInputError.code, f"Cannot read {src.name}: {exc.strerror or exc}")


def _classify(
    src: Path, target: str, classes: dict[str, tuple[type[Converter], str]], *, in_place: bool
) -> BatchItem:
    """Find the converter for one input, or why it is skipped or fails."""
    size, read = _read(src)
    if not isinstance(read, str):
        return _item(src, size, read)
    if read == target and not in_place:
        return _item(src, size, Skipped("same_format", f"already {target}"), source=read)
    try:
        cls = registry.find(read, target)
    except UnsupportedConversionError:
        skipped = Skipped("unsupported", f"{read} -> {target} is not supported")
        return _item(src, size, skipped, source=read)
    try:
        _check_requirements(cls)
    except MissingToolError as exc:
        failed = Failed(exc.code, str(exc))
        return _item(src, size, failed, source=read, converter=cls.name)
    classes.setdefault(cls.name, (cls, read))
    return _item(src, size, None, source=read, converter=cls.name)


@dataclass(frozen=True, slots=True)
class _Fit:
    """The options one converter uses in this batch, and the given ones it does not."""

    options: dict[str, object]
    secrets: dict[str, SecretStr]
    dropped: tuple[str, ...]


def _fit_options(
    classes: Mapping[str, tuple[type[Converter], str]],
    target: str,
    options: Mapping[str, Mapping[str, object]],
) -> dict[str, _Fit]:
    """Fit the given options to each converter; raise for a value every holder rejects."""
    given = sorted({key for opts in options.values() for key in opts})
    fits: dict[str, _Fit] = {}
    holders: dict[str, int] = {}
    rejections: dict[str, list[InvalidOptionsError]] = {}
    for conv_name, (cls, source) in classes.items():
        kept = {
            key: value
            for key, value in options.get(conv_name, {}).items()
            if key in cls.model_fields and cls.applies(key, target)
        }
        for key in kept:
            holders[key] = holders.get(key, 0) + 1
        converter, rejected = _validate(cls, kept, _Request(Path(), source, target))
        for key, err in rejected.items():
            rejections.setdefault(key, []).append(err)
        dropped = tuple(key for key in given if key not in kept or key in rejected)
        fits[conv_name] = _Fit(_dump_options(converter), _secret_options(converter), dropped)
    for key, errs in rejections.items():
        if len(errs) == holders[key]:
            raise errs[0]
    return fits


def _validate(
    cls: type[Converter], kept: dict[str, object], request: _Request
) -> tuple[Converter, dict[str, InvalidOptionsError]]:
    """Validate `kept`, leaving out the options the converter rejects until the rest pass."""
    rejected: dict[str, InvalidOptionsError] = {}
    while True:
        try:
            converter = _build(cls, kept, request, strings=False)
        except InvalidOptionsError as err:
            names = {str(e["loc"][0]) for e in err.errors if e["loc"] and e["loc"][0] in kept}
            if not kept:
                raise
            for key in names or set(kept):
                rejected[key] = err
            kept = {k: v for k, v in kept.items() if k not in rejected}
        else:
            return converter, rejected


def _with_fit(item: BatchItem, fits: Mapping[str, _Fit]) -> BatchItem:
    fit = fits[str(item.converter)]
    return replace(item, options=dict(fit.options), secrets=dict(fit.secrets), dropped=fit.dropped)


def _planned_path(
    entry: BatchInput, target: str, n: int, *, out_dir: Path | None, name: str | None
) -> Path:
    src = entry.src
    if out_dir is None:
        folder = src.parent
    else:
        folder = out_dir / entry.relative if entry.relative is not None else out_dir
    file_name = (
        f"{src.stem}.{target}"
        if name is None
        else render_name(name, src=src, target_ext=target, n=n)
    )
    return folder / file_name


def _key(path: Path) -> str:
    """The same key for every spelling of a path: absolute, and case-folded."""
    return str(path.absolute()).casefold()


def _name_outputs(  # noqa: PLR0913 - everything after `target` is keyword-only
    items: list[BatchItem],
    ordered: list[BatchInput],
    target: str,
    *,
    out_dir: Path | None,
    name: str | None,
    in_place: bool,
) -> list[BatchItem]:
    """Set each planned item's output; a later item that clashes gets the first free `-N`.

    An output never lands on another input, whatever the existing-output policy: such an output
    is numbered too, so no original is ever replaced. The one exception is `in_place`: a file
    already in `target` keeps its own path, which `--replace` takes over after the original is
    moved to the trash.
    """
    planned = [
        None
        if item.outcome is not None
        else entry.src
        if in_place and item.source_format == target
        else _planned_path(entry, target, n, out_dir=out_dir, name=name)
        for n, (entry, item) in enumerate(zip(ordered, items, strict=True), start=1)
    ]
    inputs = {_key(entry.src) for entry in ordered}
    blocked = inputs | {_key(path) for path in planned if path is not None}
    claimed = set(inputs)
    named: list[BatchItem] = []
    for item, path in zip(items, planned, strict=True):
        if path is None:
            named.append(item)
        elif in_place and item.source_format == target:
            named.append(replace(item, output=path))
        elif _key(path) not in claimed:
            claimed.add(_key(path))
            named.append(replace(item, output=path))
        else:
            numbered = _numbered(path, blocked)
            blocked.add(_key(numbered))
            named.append(replace(item, output=numbered, renamed_from=path))
    return named


def _numbered(path: Path, blocked: set[str]) -> Path:
    n = 1
    while _key(candidate := path.with_name(f"{path.stem}-{n}{path.suffix}")) in blocked:
        n += 1
    return candidate


def _apply_existing(item: BatchItem, policy: ExistingPolicy) -> BatchItem:
    """Apply `policy` to an item whose output already exists on disk."""
    output = item.output
    if output is None or output == item.src or not output.exists():
        return item
    match policy:
        case "overwrite":
            return replace(item, replace=True)
        case "skip":
            return replace(item, outcome=Skipped("exists", f"{output.name} exists"))
        case "update" if output.stat().st_mtime >= item.src.stat().st_mtime:
            return replace(item, outcome=Skipped("up_to_date", f"{output.name} is up to date"))
        case "update":
            return replace(item, replace=True)
        case _:
            failed = Failed(OutputExistsError.code, f"{output} already exists")
            return replace(item, outcome=failed)
