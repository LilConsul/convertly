"""The only entry points callers use: `convert()` (CLI, API) and `run_job()` (worker).

Flow: preflight (size, detection) -> find converter -> validate options with context ->
run in a private work directory -> zip several outputs -> move the result into place.
No Pydantic ValidationError ever escapes; everything raised is a ConvertlyError.
"""

import os
import shutil
import tempfile
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import FilePath, ValidationError, validate_call

from convertly_core.errors import (
    ConversionFailed,
    ConvertlyError,
    InputTooLarge,
    InvalidInput,
    InvalidOptions,
    OutputExists,
    UnsupportedConversion,
)
from convertly_core.formats import FORMATS, detect_format
from convertly_core.framework import registry
from convertly_core.framework.converter import Converter
from convertly_core.models.jobs import JobSpec
from convertly_core.models.results import ConversionResult
from convertly_core.options.types import FormatName
from convertly_core.settings import get_settings


def _safe_errors(exc: ValidationError) -> list[dict[str, Any]]:
    """Field locations and messages only: never the input values (passwords)."""
    return exc.errors(include_url=False, include_context=False, include_input=False)


def convert(
    src: Path | str,
    target: str,
    options: Mapping[str, Any] | None = None,
    *,
    out_dir: Path | str | None = None,
    overwrite: bool = False,
    options_are_strings: bool = False,
) -> ConversionResult:
    """Convert `src` to `target`. `options_are_strings=True` parses CLI-style string values."""
    try:
        return _convert_validated(
            src=Path(src),
            target=target,
            options=dict(options or {}),
            out_dir=None if out_dir is None else Path(out_dir),
            overwrite=overwrite,
            options_are_strings=options_are_strings,
        )
    except ValidationError as exc:
        failure = _argument_error(exc, src, target)
    # Raised outside `except` so the ValidationError (which holds raw input values,
    # e.g. passwords) is not chained onto the error as __context__.
    raise failure


def _argument_error(exc: ValidationError, src: Path | str, target: str) -> ConvertlyError:
    match exc.errors()[0]["loc"][:1]:
        case ("src",):
            return InvalidInput(t"Cannot read {src}: no such file")
        case ("target",):
            return UnsupportedConversion(t"Unknown target format {target}")
        case _:
            return InvalidOptions(t"Invalid arguments", errors=_safe_errors(exc))


@validate_call(validate_return=True)
def _convert_validated(
    *,
    src: FilePath,
    target: FormatName,
    options: dict[str, Any],
    out_dir: Path | None,
    overwrite: bool,
    options_are_strings: bool,
) -> ConversionResult:
    source = _preflight(src)
    cls = registry.find(source, target)
    converter = _build(cls, options, source, target, options_are_strings)
    return _execute(converter, src, source, target, out_dir or src.parent, overwrite)


def run_job(job: JobSpec) -> ConversionResult:
    """Run an already-validated `Job` (the worker's entry point)."""
    source = _preflight(job.src)
    return _execute(
        job.converter, job.src, source, job.target, job.out_dir or job.src.parent, False
    )


def _preflight(src: Path) -> str:
    try:
        size = src.stat().st_size
        limit = get_settings().max_input_size
        if size > limit:
            raise InputTooLarge(t"{src.name} is {size} bytes; the limit is {limit} bytes")
        return detect_format(src)
    except OSError as exc:
        failure = InvalidInput(t"Cannot read {src.name}: {exc.strerror or exc}")
    raise failure


def _build(
    cls: type[Converter], options: dict[str, Any], source: str, target: str, strings: bool
) -> Converter:
    context = {"source": source, "target": target}
    try:
        if strings:
            return cls.model_validate_strings(options, context=context)
        return cls.model_validate(options, context=context)
    except ValidationError as exc:
        failure = InvalidOptions(t"Invalid options for {cls.name}", errors=_safe_errors(exc))
    raise failure  # outside `except`: see convert()


def _zip(files: list[Path], dest: Path, compress: bool) -> Path:
    method = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    with zipfile.ZipFile(dest, "w", compression=method) as z:
        for f in files:
            z.write(f, arcname=f.name)
    return dest


def _place(produced: Path, dest: Path) -> None:
    """Put `produced` at `dest` without ever leaving `dest` missing or half-written.

    The file is first copied next to `dest` (same folder, so the same drive), then swapped
    in with an atomic `os.replace`. An existing `dest` stays intact until that last step.
    """
    staging = dest.with_name(f".{dest.name}.convertly-tmp")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(produced, staging)
        os.replace(staging, dest)
    except OSError as exc:
        staging.unlink(missing_ok=True)
        failure = ConversionFailed(t"Could not write {dest}: {exc.strerror or exc}")
    else:
        return
    raise failure


def _execute(
    converter: Converter, src: Path, source: str, target: str, out_dir: Path, overwrite: bool
) -> ConversionResult:
    temp_root = get_settings().temp_dir
    temp_root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="convertly-", dir=temp_root))
    try:
        out = converter.run(src, target, work)
        members: list[str] = []
        if len(out.files) == 1:
            produced, dest_name = out.files[0], f"{src.stem}.{target}"
        else:
            dest_name = f"{src.stem}.zip"
            members = [f.name for f in out.files]
            package = work / "_package"
            package.mkdir()
            produced = _zip(out.files, package / dest_name, not FORMATS[target].compressed)
        dest = out_dir / dest_name
        if dest.exists() and not overwrite:
            raise OutputExists(t"{dest} already exists (pass overwrite to replace it)")
        _place(produced, dest)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return ConversionResult(
        output=dest,
        files=members,
        source_format=source,
        target_format=target,
        converter=converter.name,
        report=out.report,
    )
