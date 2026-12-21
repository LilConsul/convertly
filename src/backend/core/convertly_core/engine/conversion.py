"""The only entry point callers use: `convert()` (CLI, API).

Flow: preflight (size, detection) -> find converter -> validate options with context ->
run in a private work directory -> zip several outputs -> move the result into place.
No Pydantic ValidationError ever escapes; everything raised is a ConvertlyError.
"""

import contextlib
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import FilePath, SecretStr, ValidationError, validate_call

from convertly_core.core_settings import core_settings
from convertly_core.errors import (
    ConversionFailedError,
    ConvertlyError,
    ErrorDetail,
    InputTooLargeError,
    InvalidInputError,
    InvalidOptionsError,
    MissingToolError,
    OutputExistsError,
    UnsupportedConversionError,
)
from convertly_core.formats import FORMATS, detect_format, normalize_format
from convertly_core.framework import Converter, catalog, registry
from convertly_core.framework.cancel import raise_if_cancelled
from convertly_core.framework.models import ConversionResult
from convertly_core.framework.options import FormatName
from convertly_core.framework.process import remove_tree
from convertly_core.framework.progress import Progress, ProgressCallback, guarded
from convertly_core.framework.requirements import check
from convertly_core.infra.names import sanitize_filename

if TYPE_CHECKING:
    from collections.abc import Mapping

    from convertly_core.framework.models import ConverterOutput


def _safe_errors(exc: ValidationError) -> list[ErrorDetail]:
    """Field locations and messages only: never the input values."""
    return [ErrorDetail(loc=e["loc"], msg=e["msg"], type=e["type"]) for e in exc.errors()]


def convert(  # noqa: PLR0913 - public API; everything after `options` is keyword-only
    src: Path | str,
    target: str,
    options: Mapping[str, Any] | None = None,
    *,
    out_dir: Path | str | None = None,
    overwrite: bool = False,
    options_are_strings: bool = False,
    progress: ProgressCallback | None = None,
    source_format: str | None = None,
    source_name: str | None = None,
    name: str | None = None,
) -> ConversionResult:
    """Convert `src` to `target`. `options_are_strings=True` parses CLI-style string values.

    `name` is the result's file name, extension included (None: `<stem>.<target>`). When the
    converter yields several files they are zipped as `<name's stem>.zip`. A name that holds a
    path separator raises InvalidOptionsError.

    `source_format` is the format of `src` when the caller already knows it (the worker: the
    API detected it on upload, and a stored blob has no extension to detect a text format by).
    None detects it from the file. `source_name` supplies the original upload name for an
    archive member when the storage path is a hash.

    `progress` receives `Progress(0.0, "start")` before the converter runs, whatever the
    converter reports, and `Progress(1.0, "done")` once the output is in place. An error
    raised by `progress` is logged and never fails the conversion.
    """
    try:
        return _convert_validated(
            src=Path(src),
            target=target,
            options=dict(options or {}),
            out_dir=None if out_dir is None else Path(out_dir),
            overwrite=overwrite,
            options_are_strings=options_are_strings,
            progress=progress,
            source_format=source_format,
            source_name=source_name,
            name=name,
        )
    except ValidationError as exc:
        failure = _argument_error(exc, src, target)
    # Raised outside `except` so the ValidationError (which holds raw input values,
    # e.g. passwords) is not chained onto the error as __context__.
    raise failure


def _argument_error(exc: ValidationError, src: Path | str, target: str) -> ConvertlyError:
    match exc.errors()[0]["loc"][:1]:
        case ("src",):
            return InvalidInputError(f"Cannot read {src}: no such file")
        case ("target",):
            return UnsupportedConversionError(
                f"Unknown target format {target}",
                suggestions=tuple(catalog.suggest_format(target)),
            )
        case _:
            return InvalidOptionsError("Invalid arguments", errors=_safe_errors(exc))


@validate_call(validate_return=True)
def _convert_validated(  # noqa: PLR0913 - mirrors convert()
    *,
    src: FilePath,
    target: FormatName,
    options: dict[str, Any],
    out_dir: Path | None,
    overwrite: bool,
    options_are_strings: bool,
    progress: ProgressCallback | None,
    source_format: FormatName | None,
    source_name: str | None,
    name: str | None,
) -> ConversionResult:
    _check_name(name)
    request = _Request(src=src, source=_preflight(src, source_format), target=target)
    cls = registry.find(request.source, request.target)
    converter = _build(cls, options, request, strings=options_are_strings)
    return _execute(
        converter,
        request,
        source_name=source_name or src.name,
        out_dir=out_dir or src.parent,
        overwrite=overwrite,
        progress=guarded(progress) if progress else _ignore_progress,
        name=name,
    )


def _ignore_progress(_progress: Progress, /) -> None:
    """The default progress callback: drop the report."""


@dataclass(frozen=True, slots=True)
class _Request:
    """A validated conversion: the input file, its detected format and the target format."""

    src: Path
    source: str
    target: str


def _preflight(src: Path, known: str | None = None) -> str:
    """Check the size of `src` and return its format: `known`, else detected from the file."""
    try:
        size = src.stat().st_size
        limit = core_settings.max_input_size
        if size > limit:
            raise InputTooLargeError(f"{src.name} is {size} bytes; the limit is {limit} bytes")
        return known if known is not None else detect_format(src)
    except OSError as exc:
        failure = InvalidInputError(f"Cannot read {src.name}: {exc.strerror or exc}")
    raise failure


def _build(
    cls: type[Converter], options: dict[str, Any], request: _Request, *, strings: bool
) -> Converter:
    context = {"source": request.source, "target": request.target}
    try:
        if strings:
            return cls.model_validate_strings(options, context=context)
        return cls.model_validate(options, context=context)
    except ValidationError as exc:
        failure = InvalidOptionsError(f"Invalid options for {cls.name}", errors=_safe_errors(exc))
    raise failure  # outside `except`: see convert()


@dataclass(frozen=True, slots=True)
class CheckedConversion:
    """A conversion that passed `validate_conversion`.

    Attributes:
        target: Canonical target format.
        converter: Name of the converter that will run it.
        queue: Queue the converter asks for (``fast`` or ``slow``).
        options: Validated public options including defaults.
        submitted_options: Public inputs with their original spelling and values.
    """

    target: str
    converter: str
    queue: str
    options: dict[str, object]
    secrets: dict[str, SecretStr] = field(default_factory=dict, repr=False)
    submitted_options: dict[str, Any] = field(default_factory=dict, repr=False)


def _check_requirements(cls: type[Converter]) -> None:
    for req in cls.requires:
        if (reason := check(req)) is not None:
            raise MissingToolError(f"{cls.name}: {reason}")


def _split_options(converter: Converter) -> tuple[dict[str, object], dict[str, SecretStr]]:
    """Split validated secrets from public JSON options, including defaults."""
    secrets: dict[str, SecretStr] = {
        name: value for name, value in converter if isinstance(value, SecretStr)
    }
    return {**converter.model_dump(mode="json", exclude=set(secrets))}, secrets


def validate_conversion(
    source: str,
    target: str,
    options: Mapping[str, Any] | None = None,
    *,
    check_requirements: bool = True,
) -> CheckedConversion:
    """Check a conversion before it is queued, without touching any file.

    Finds the converter for `source` -> `target`, checks that it can run on this machine and
    validates `options` against it, the same way `convert` will when the job runs.
    `check_requirements=False` skips the requirement check, for a caller (the API) that is not
    where the conversion runs and learns from the workers which converters can.

    Raises:
        UnsupportedConversionError: No converter handles the pair, or a format is unknown.
        MissingToolError: The converter's requirements are missing on this machine (only with
            `check_requirements`).
        InvalidOptionsError: The options do not validate; `errors` holds the field locations.
    """
    cls = registry.find(source, target)
    if check_requirements:
        _check_requirements(cls)
    request = _Request(src=Path(), source=normalize_format(source), target=normalize_format(target))
    submitted = dict(options or {})
    converter = _build(cls, submitted, request, strings=False)
    public, secrets = _split_options(converter)
    public_keys = set(public)
    for name in public:
        alias = cls.model_fields[name].validation_alias
        if isinstance(alias, str):
            public_keys.add(alias)
    return CheckedConversion(
        target=request.target,
        converter=cls.name,
        queue=cls.queue,
        options=public,
        secrets=secrets,
        submitted_options={key: value for key, value in submitted.items() if key in public_keys},
    )


@dataclass(frozen=True, slots=True)
class ConversionPlan:
    """What `convert` would do, worked out without converting anything."""

    source_format: str
    target_format: str
    converter: str
    options: dict[str, object]
    output: Path


def plan_conversion(  # noqa: PLR0913 - public API; everything after `options` is keyword-only
    src: Path | str,
    target: str,
    options: Mapping[str, Any] | None = None,
    *,
    out_dir: Path | str | None = None,
    overwrite: bool = False,
    name: str | None = None,
) -> ConversionPlan:
    """Check a conversion and name its output without running it (a dry run).

    Raises what `convert` raises before it starts converting: InvalidInputError,
    InputTooLargeError, UnsupportedConversionError, MissingToolError, InvalidOptionsError
    and OutputExistsError. The output name assumes a single output file; `name` is as in
    `convert`.
    """
    try:
        return _plan_validated(
            src=Path(src),
            target=target,
            options=dict(options or {}),
            out_dir=None if out_dir is None else Path(out_dir),
            overwrite=overwrite,
            name=name,
        )
    except ValidationError as exc:
        failure = _argument_error(exc, src, target)
    raise failure  # outside `except`: see convert()


@validate_call(validate_return=True)
def _plan_validated(  # noqa: PLR0913 - mirrors plan_conversion()
    *,
    src: FilePath,
    target: FormatName,
    options: dict[str, Any],
    out_dir: Path | None,
    overwrite: bool,
    name: str | None,
) -> ConversionPlan:
    _check_name(name)
    request = _Request(src=src, source=_preflight(src), target=target)
    cls = registry.find(request.source, request.target)
    _check_requirements(cls)
    converter = _build(cls, options, request, strings=False)
    output = _destination(src, out_dir or src.parent, _output_name(src, target, name=name))
    if output.exists() and not overwrite:
        raise OutputExistsError(f"{output} already exists")
    public, _ = _split_options(converter)
    return ConversionPlan(
        source_format=request.source,
        target_format=target,
        converter=cls.name,
        options=public,
        output=output,
    )


def _check_name(name: str | None) -> None:
    if name is not None and ("/" in name or "\\" in name):
        message = "name must be a file name, not a path"
        raise InvalidOptionsError(
            message, errors=[ErrorDetail(loc=("name",), msg=message, type="value_error")]
        )


def _output_name(src: Path, target: str, *, several: bool = False, name: str | None = None) -> str:
    """The result's file name: `name`, else the stem and the target's extension; `<stem>.zip` for several files."""
    if name is not None:
        return f"{Path(name).stem}.zip" if several else name
    return f"{src.stem}.zip" if several else f"{src.stem}.{FORMATS[target].saved_as}"


def _destination(src: Path, folder: Path, name: str) -> Path:
    """Where the result goes: `folder / name`.

    A result that would land on its own input (same format and folder, or a `name` that is the
    input's) gets the first free `<stem>-N` name instead, so the original is always kept, even
    with `overwrite`.
    """
    dest = folder / name
    if not (dest.exists() and dest.samefile(src)):
        return dest
    n = 1
    while (candidate := dest.with_name(f"{dest.stem}-{n}{dest.suffix}")).exists():
        n += 1
    return candidate


def _zip(
    out: ConverterOutput, dest: Path, *, root: Path, source_name: str, compress: bool
) -> list[str]:
    method = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    with zipfile.ZipFile(dest, "w", compression=method) as z:
        for f in out.files:
            member = f.relative_to(root).as_posix()
            if f == out.primary:
                member = Path(sanitize_filename(source_name)).with_suffix(f.suffix).name
            z.write(f, arcname=member)
        return z.namelist()


def _place(produced: Path, dest: Path) -> None:
    """Put `produced` at `dest` without ever leaving `dest` missing or half-written.

    The file is first copied next to `dest` (same folder, so the same drive), then swapped
    in with an atomic `os.replace`. An existing `dest` stays intact until that last step.
    """
    staging = dest.with_name(f".{dest.name}.convertly-tmp")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(produced, staging)
        Path(staging).replace(dest)
    except OSError as exc:
        # Best effort: if dest.parent is not a directory, unlinking fails too (on POSIX).
        with contextlib.suppress(OSError):
            staging.unlink(missing_ok=True)
        failure = ConversionFailedError(f"Could not write {dest}: {exc.strerror or exc}")
    else:
        return
    raise failure


def _execute(  # noqa: PLR0913 - one keyword per `convert` setting
    converter: Converter,
    request: _Request,
    *,
    source_name: str,
    out_dir: Path,
    overwrite: bool,
    progress: ProgressCallback,
    name: str | None = None,
) -> ConversionResult:
    src, source, target = request.src, request.source, request.target
    temp_root = core_settings.temp_dir
    temp_root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="convertly-", dir=temp_root))
    try:
        progress(Progress(0.0, "start"))
        raise_if_cancelled()
        out = converter.run(src, source, target, work, progress=progress)
        members: list[str] = []
        dest_name = _output_name(src, target, several=len(out.files) != 1, name=name)
        if len(out.files) == 1:
            produced = out.files[0]
        else:
            package = work / "_package"
            package.mkdir()
            produced = package / dest_name
            members = _zip(
                out,
                produced,
                root=work,
                source_name=source_name,
                compress=not FORMATS[target].compressed,
            )
        dest = _destination(src, out_dir, dest_name)
        if dest.exists() and not overwrite:
            raise OutputExistsError(f"{dest} already exists")
        raise_if_cancelled()
        _place(produced, dest)
    finally:
        remove_tree(work)
    progress(Progress(1.0, "done"))
    return ConversionResult(
        output=dest,
        files=members,
        source_format=request.source,
        target_format=target,
        converter=converter.name,
        report=out.report,
    )
