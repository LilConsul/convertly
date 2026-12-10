"""The two bodies of ``POST /conversions``: JSON (`ConversionIn`) or the file itself (multipart).

The route reads its body itself, so it can take either. A JSON body is answered like a body
FastAPI parsed (same ``400`` errors); a multipart body is streamed like ``POST /files`` and its
small text parts, ``targets`` and ``options``, are checked here.
"""

from typing import TYPE_CHECKING, Final

from fastapi.exceptions import RequestValidationError
from pydantic import JsonValue, TypeAdapter, ValidationError
from python_multipart.multipart import parse_options_header

from convertly_api.common.errors import (
    BatchNotSupportedHttpError,
    ErrorTargetOut,
    InvalidFieldHttpError,
    InvalidOptionsHttpError,
    MissingFieldHttpError,
    UnsupportedContentTypeHttpError,
)
from convertly_api.conversions.schemas import ConversionIn
from convertly_api.files.uploads import receive_checked_upload

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fastapi import Request

    from convertly_api.files.uploads import Upload
    from convertly_core.infra.storage import Storage

MULTIPART: Final = "multipart/form-data"
# The text parts of a one-shot submit.
FIELDS: Final = frozenset({"targets", "options"})

_TARGETS: Final = ErrorTargetOut(type="field", name="targets")
_OPTIONS: Final = ErrorTargetOut(type="field", name="options")
_TARGET_LIST: Final = TypeAdapter(list[str])
_OPTION_OBJECT: Final = TypeAdapter(dict[str, JsonValue])


def media_type(request: Request) -> str:
    """The request's media type, lower-cased and without parameters; empty when it has none."""
    kind, _ = parse_options_header(request.headers.get("content-type", ""))
    return kind.decode("latin-1").lower()


def _is_json(kind: str) -> bool:
    return kind == "application/json" or (
        kind.startswith("application/") and kind.endswith("+json")
    )


async def json_body(request: Request, kind: str) -> ConversionIn:
    """The JSON body as `ConversionIn`; invalid is answered like FastAPI's own body errors.

    As FastAPI did for a declared body: an empty body is a missing one, whatever its type, and
    only ``application/json`` or ``application/*+json`` is parsed (strict content type).
    """
    if kind and not _is_json(kind):
        raise UnsupportedContentTypeHttpError
    raw = await request.body()
    if not raw:
        missing = {"type": "missing", "loc": ("body",), "msg": "Field required", "input": None}
        raise RequestValidationError([missing], body=raw)
    if not kind:
        raise UnsupportedContentTypeHttpError
    try:
        return ConversionIn.model_validate_json(raw)
    except ValidationError as exc:
        errors = [
            {**error, "loc": ("body", *error["loc"])}
            for error in exc.errors(include_url=False, include_context=False)
        ]
        raise RequestValidationError(errors, body=raw) from None


def _targets(parts: list[str]) -> list[str]:
    """The targets in the ``targets`` parts: each one format key or a JSON array of them.

    Raises:
        InvalidFieldHttpError: A JSON array that does not parse or holds a non-string.
        MissingFieldHttpError: No target at all.
        BatchNotSupportedHttpError: More than one target.
    """
    targets: list[str] = []
    for raw in parts:
        part = raw.strip()
        if not part.startswith("["):
            targets += [part] if part else []
            continue
        try:
            targets += _TARGET_LIST.validate_json(part)
        except ValidationError:
            raise InvalidFieldHttpError(
                "`targets` must be a format key or a JSON array of them.", target=_TARGETS
            ) from None
    if not targets:
        raise MissingFieldHttpError("`targets` is missing.", target=_TARGETS)
    if len(targets) > 1:
        raise BatchNotSupportedHttpError
    return targets


def _options(parts: list[str]) -> dict[str, JsonValue]:
    """The converter options in the one ``options`` part, a JSON object; none is ``{}``.

    Raises:
        InvalidOptionsHttpError: More than one part, or one that is not a JSON object.
    """
    if not parts:
        return {}
    if len(parts) > 1:
        raise InvalidOptionsHttpError("Send `options` once, as one JSON object.", target=_OPTIONS)
    try:
        return _OPTION_OBJECT.validate_json(parts[0])
    except ValidationError:
        raise InvalidOptionsHttpError("`options` must be a JSON object.", target=_OPTIONS) from None


def check_fields(fields: Mapping[str, list[str]]) -> None:
    """Check the ``targets`` and ``options`` parts that arrived so far, before the file is read.

    Raises:
        BadRequestHttpError: As `conversion_fields`, for the parts that are there.
    """
    if "targets" in fields:
        _targets(fields["targets"])
    if "options" in fields:
        _options(fields["options"])


def conversion_fields(fields: Mapping[str, list[str]]) -> tuple[list[str], dict[str, JsonValue]]:
    """The targets and options of a one-shot submit, from its text parts.

    Raises:
        MissingFieldHttpError: No ``targets`` part (or only empty ones).
        BatchNotSupportedHttpError: More than one target.
        InvalidFieldHttpError: A ``targets`` part that is a malformed JSON array.
        InvalidOptionsHttpError: ``options`` is not one JSON object.
    """
    return _targets(fields.get("targets", [])), _options(fields.get("options", []))


async def receive_one_shot(
    request: Request, storage: Storage, *, content_digest: str | None
) -> Upload:
    """Stream a one-shot submit's file and collect its ``targets`` and ``options``.

    Parts sent before the file are checked before it is read, so a bad one stores nothing.
    """
    return await receive_checked_upload(
        request,
        storage,
        content_digest=content_digest,
        fields=FIELDS,
        before_file=check_fields,
    )
