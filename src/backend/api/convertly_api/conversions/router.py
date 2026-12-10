"""Conversions: validate, pin the source, queue the conversion, report status. Never converts."""

from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from python_multipart.multipart import parse_options_header

from convertly_api.common.dependencies import RedisDep, StorageDep
from convertly_api.common.errors import (
    BatchNotSupportedHttpError,
    DigestMismatchHttpError,
    IdempotencyKeyReusedHttpError,
    InputTooLargeHttpError,
    InvalidDigestHttpError,
    InvalidFieldHttpError,
    InvalidInputHttpError,
    InvalidOptionsHttpError,
    InvalidPageTokenHttpError,
    MalformedBodyHttpError,
    MissingFieldHttpError,
    MissingFilePartHttpError,
    MissingToolHttpError,
    NotFoundHttpError,
    RequestInProgressHttpError,
    ServiceUnavailableHttpError,
    SessionExpiredHttpError,
    StorageUnavailableHttpError,
    UnsupportedContentTypeHttpError,
    UnsupportedHttpError,
    error_responses,
)
from convertly_api.conversions import service
from convertly_api.conversions.schemas import (
    ConversionIn,
    ConversionListOut,
    ConversionOut,
    conversion_href,
    conversions_page_href,
)
from convertly_api.files.digest import parse_content_digest
from convertly_api.files.uploads import TEXT_PART_LIMIT, check_declared_size, receive_upload
from convertly_api.sessions.dependencies import OptionalSessionDep, SessionDep
from convertly_core.infra.records import ConversionRecord, ConversionStatus  # noqa: TC001
from convertly_core.settings import settings

router = APIRouter(prefix="/conversions", tags=["conversions"])

POLL_AFTER_SECONDS: Final = 1

_ERRORS: Final = (SessionExpiredHttpError, NotFoundHttpError)


# The body is read by hand, so both media types are declared here; `ConversionIn` is added to
# the schema's components by `common.openapi`.
_SUBMIT_BODY: Final = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {"schema": {"$ref": "#/components/schemas/ConversionIn"}},
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "description": "Text parts may come before or after `file`; together they "
                    "are at most 64 KiB. Other parts are ignored.",
                    "required": ["file", "targets"],
                    "properties": {
                        "file": {
                            "type": "string",
                            "format": "binary",
                            "description": "The file to convert, stored as by `POST /files`.",
                        },
                        "targets": {
                            "type": "string",
                            "maxLength": TEXT_PART_LIMIT,
                            "description": "One target format, e.g. `webp`, or a JSON array of "
                            'one, e.g. `["webp"]`.',
                        },
                        "options": {
                            "type": "string",
                            "maxLength": TEXT_PART_LIMIT,
                            "description": "Converter options as a JSON object, e.g. "
                            '`{"quality": 80}`.',
                        },
                    },
                },
                "example": {"targets": "webp", "options": '{"quality": 80}'},
            },
        },
    }
}


def _is_json(media_type: str) -> bool:
    return media_type == "application/json" or (
        media_type.startswith("application/") and media_type.endswith("+json")
    )


async def _json_body(request: Request, media_type: str) -> ConversionIn:
    """The JSON body as `ConversionIn`; invalid is answered like FastAPI's own body errors.

    As FastAPI did for a declared body: an empty body is a missing one, whatever its type, and
    only ``application/json`` or ``application/*+json`` is parsed (strict content type).
    """
    if media_type and not _is_json(media_type):
        raise UnsupportedContentTypeHttpError
    raw = await request.body()
    if not raw:
        missing = {"type": "missing", "loc": ("body",), "msg": "Field required", "input": None}
        raise RequestValidationError([missing], body=raw)
    if not media_type:
        raise UnsupportedContentTypeHttpError
    try:
        return ConversionIn.model_validate_json(raw)
    except ValidationError as exc:
        errors = [
            {**error, "loc": ("body", *error["loc"])}
            for error in exc.errors(include_url=False, include_context=False)
        ]
        raise RequestValidationError(errors, body=raw) from None


@router.post(
    "",
    status_code=HTTPStatus.ACCEPTED,
    openapi_extra=_SUBMIT_BODY,
    responses=error_responses(
        BatchNotSupportedHttpError,
        UnsupportedHttpError,
        InvalidOptionsHttpError,
        MissingFieldHttpError,
        InvalidFieldHttpError,
        UnsupportedContentTypeHttpError,
        MalformedBodyHttpError,
        MissingFilePartHttpError,
        InvalidDigestHttpError,
        DigestMismatchHttpError,
        SessionExpiredHttpError,
        NotFoundHttpError,
        IdempotencyKeyReusedHttpError,
        RequestInProgressHttpError,
        InputTooLargeHttpError,
        InvalidInputHttpError,
        MissingToolHttpError,
        ServiceUnavailableHttpError,
        StorageUnavailableHttpError,
    ),
)
async def create_conversion(  # noqa: PLR0913 - the dependencies plus the optional headers
    *,
    request: Request,
    response: Response,
    session: SessionDep,
    redis: RedisDep,
    storage: StorageDep,
    idempotency_key: Annotated[
        str | None,
        Header(
            alias="Idempotency-Key",
            description=(
                "1 to 255 printable ASCII characters. A retry with the same key and body returns "
                "the original conversion (same `Location`) instead of queuing another; keys are "
                "per session and kept 24 hours. For a multipart body the file's hash, `targets` "
                "and `options` make the body."
            ),
        ),
    ] = None,
    content_digest: Annotated[
        str | None,
        Header(
            alias="Content-Digest",
            description=(
                "Multipart only. Optional RFC 9530 digest of the file's bytes (not of the "
                "multipart body), e.g. `sha-256=:<base64>:`. Only `sha-256` is checked; a file "
                "that does not match is refused with `digest_mismatch`."
            ),
        ),
    ] = None,
) -> ConversionOut:
    """Queue a conversion. Poll ``Location`` for its status.

    Send JSON (`ConversionIn`) to convert a file uploaded before, or ``multipart/form-data``
    with the file itself (part ``file``) plus ``targets`` and ``options``: the file is stored
    as by ``POST /files`` (or matched to this session's file with the same content), then
    submitted. The file stays when the submit fails; ``GET /files?sha256=`` finds it again.
    """
    kind, _ = parse_options_header(request.headers.get("content-type", ""))
    media_type = kind.decode("latin-1").lower()
    if media_type == "multipart/form-data":
        record = await _submit_upload(
            request,
            storage,
            redis,
            owner=session.owner,
            idempotency_key=idempotency_key,
            content_digest=content_digest,
        )
    else:
        body = await _json_body(request, media_type)
        record = await service.submit(
            redis, body, owner=session.owner, idempotency_key=idempotency_key
        )
    response.headers["Location"] = conversion_href(record.id)
    response.headers["Retry-After"] = str(POLL_AFTER_SECONDS)
    return ConversionOut.of(record)


async def _submit_upload(  # noqa: PLR0913 - what the route gathered
    request: Request,
    storage: StorageDep,
    redis: RedisDep,
    *,
    owner: str,
    idempotency_key: str | None,
    content_digest: str | None,
) -> ConversionRecord:
    """Receive the file and its fields, then store and submit it.

    The headers are checked before the body is read, so a bad one stores nothing.
    """
    expected_sha256 = parse_content_digest(content_digest)
    if idempotency_key is not None:
        service.check_idempotency_key(idempotency_key)
    check_declared_size(request, settings.max_upload_size)
    upload = await receive_upload(
        request,
        storage,
        settings.max_upload_size,
        expected_sha256=expected_sha256,
        fields=frozenset({"targets", "options"}),
        before_file=service.check_fields,
    )
    return await service.submit_upload(
        redis, storage, upload, owner=owner, idempotency_key=idempotency_key
    )


@router.get(
    "",
    responses=error_responses(
        InvalidFieldHttpError, InvalidPageTokenHttpError, SessionExpiredHttpError
    ),
)
async def list_conversions(  # noqa: PLR0913 - the dependencies plus the query parameters
    session: OptionalSessionDep,
    redis: RedisDep,
    *,
    limit: Annotated[int, Query(ge=1, le=100, description="The most items per page.")] = 20,
    status: Annotated[
        list[ConversionStatus] | None,
        Query(description="Only conversions with one of these statuses; may repeat."),
    ] = None,
    target: Annotated[
        list[str] | None,
        Query(description='Only conversions to one of these formats, e.g. "webp"; may repeat.'),
    ] = None,
    start: Annotated[
        str | None,
        Query(description="Where the page starts: the token in a `next` link. None: the first."),
    ] = None,
) -> ConversionListOut:
    """A page of this session's conversions, newest first. Empty without a session.

    Follow `next` for the following page; it keeps the filters and `limit`.
    """
    statuses, targets = frozenset(status or ()), frozenset(target or ())
    records, next_start = await service.list_owned(
        redis, session, limit=limit, statuses=statuses, targets=targets, start=start
    )
    return ConversionListOut(
        items=[ConversionOut.of(r) for r in records],
        limit=limit,
        first=conversions_page_href(limit=limit, statuses=statuses, targets=targets),
        next=None
        if next_start is None
        else conversions_page_href(
            limit=limit, statuses=statuses, targets=targets, start=next_start
        ),
    )


@router.get("/{conversion_id}", responses=error_responses(*_ERRORS))
async def get_conversion(
    conversion_id: str, session: OptionalSessionDep, redis: RedisDep
) -> ConversionOut:
    """A conversion's status; once it succeeded, `result` links the converted file."""
    return ConversionOut.of(await service.owned_conversion(redis, conversion_id, session))


@router.delete(
    "/{conversion_id}",
    responses={
        HTTPStatus.ACCEPTED: {
            "model": ConversionOut,
            "description": "Cancel requested; the worker stops it soon",
        },
        **error_responses(*_ERRORS),
    },
)
async def cancel_conversion(
    conversion_id: str, response: Response, session: OptionalSessionDep, redis: RedisDep
) -> ConversionOut:
    """Cancel a conversion.

    ``200`` with the conversion when it is cancelled now (it was queued) or had already
    finished (left unchanged, its result kept). ``202`` when it is running: the cancel is
    requested (`cancel_requested`), and polling shows it ``cancelled`` once its worker stops.
    """
    record, requested = await service.cancel(redis, conversion_id, session)
    if requested:
        response.status_code = HTTPStatus.ACCEPTED
        response.headers["Retry-After"] = str(POLL_AFTER_SECONDS)
    return ConversionOut.of(record)
