"""Submitting conversions and reading them back. The API never converts: it queues the id."""

from typing import TYPE_CHECKING, Final

from convertly_api.common.errors import ApiError, ErrorCode, ErrorTargetOut, not_found
from convertly_api.common.ids import new_id
from convertly_api.conversions import repository
from convertly_api.files import repository as files
from convertly_core import UnsupportedConversionError, validate_conversion
from convertly_core.infra.logs import request_id
from convertly_core.infra.records import ConversionRecord, ConversionStatus, now_ms
from convertly_core.settings import settings

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_api.conversions.schemas import ConversionIn
    from convertly_api.sessions.service import Session
    from convertly_core.engine.conversion import CheckedConversion

QUEUE_NAME: Final = "fast"
LIST_LIMIT: Final = 100


def _check(body: ConversionIn, source_format: str) -> CheckedConversion:
    """Validate target and options against the converter, before anything is stored."""
    if len(body.targets) > 1:
        raise ApiError(
            400,
            ErrorCode.BATCH_NOT_SUPPORTED,
            "Only one target per conversion is supported for now.",
            target=ErrorTargetOut(type="field", name="targets"),
        )
    try:
        return validate_conversion(source_format, body.targets[0], body.options)
    except UnsupportedConversionError as exc:
        raise ApiError(
            400,
            ErrorCode.UNSUPPORTED,
            f"{exc}.",
            target=ErrorTargetOut(type="field", name="targets.0"),
        ) from None


async def submit(redis: Redis, body: ConversionIn, *, owner: str) -> ConversionRecord:
    """Validate, pin the source file, store the conversion and queue it for the scheduler."""
    now = now_ms()
    source = await files.get_file(redis, body.file_id, owner=owner, now=now)
    if source is None:
        raise not_found("File")
    checked = _check(body, source.format)
    record = ConversionRecord(
        id=new_id(),
        owner=owner,
        source_file=source.id,
        source_format=source.format,
        target=checked.target,
        converter=checked.converter,
        options=body.options,
        status=ConversionStatus.NOT_STARTED,
        queue=QUEUE_NAME,
        created_at=now,
        expires_at=now + settings.file_ttl_seconds * 1000,
        request_id=request_id.get(),
    )
    if not await repository.create_conversion(redis, record, now=now):
        raise not_found("File")
    return record


async def owned_conversion(
    redis: Redis, conversion_id: str, session: Session | None
) -> ConversionRecord:
    """The session's conversion; ``404`` for anything else, another session's included."""
    if session is None:
        raise not_found("Conversion")
    record = await repository.get_conversion(redis, conversion_id, owner=session.owner)
    if record is None:
        raise not_found("Conversion")
    return record


async def list_owned(redis: Redis, session: Session | None) -> list[ConversionRecord]:
    """The session's newest conversions (at most `LIST_LIMIT`); empty without a session."""
    if session is None:
        return []
    return await repository.list_conversions(redis, owner=session.owner, limit=LIST_LIMIT)


async def cancel(
    redis: Redis, conversion_id: str, session: Session | None
) -> tuple[ConversionRecord, bool]:
    """Cancel the session's conversion; return it and whether its worker has yet to stop it.

    A queued conversion is cancelled at once. A running one gets a cancel request, which its
    worker acts on within ``CANCEL_POLL_SECONDS`` (then the flag is True). A finished one is
    left as it is, its result included. Another session's conversion is ``404``.
    """
    record = await owned_conversion(redis, conversion_id, session)
    outcome = await repository.cancel_conversion(redis, record, now=now_ms())
    if outcome == "":
        raise not_found("Conversion")  # it expired in the meantime
    current = await owned_conversion(redis, conversion_id, session)
    return current, outcome == "requested"
