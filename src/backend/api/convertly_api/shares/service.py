"""Share links of results: making one for the session's conversion, and opening one for anyone.

A link is not stored anywhere: the token carries the conversion id and the expiry, signed. It
cannot be revoked on its own; deleting the result, or the result expiring, ends every link to it.
"""

from typing import TYPE_CHECKING

from convertly_api.common.errors import NotFoundHttpError, ResultNotReadyHttpError
from convertly_api.common.ids import from_ms
from convertly_api.conversions import repository as conversions
from convertly_api.conversions import service as conversions_service
from convertly_api.files import repository as files
from convertly_api.files import service as files_service
from convertly_api.shares import tokens
from convertly_api.shares.schemas import ShareOut, shared_href
from convertly_core.infra.records import ConversionStatus, now_ms

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from convertly_api.files.service import Download
    from convertly_api.sessions.service import Session
    from convertly_core.infra.records import FileRecord
    from convertly_core.infra.storage import Storage


async def share(redis: Redis, session: Session, conversion_id: str, ttl_seconds: int) -> ShareOut:
    """A link to the result of the session's succeeded conversion.

    It expires after `ttl_seconds`, or with the result when that comes first.

    Raises:
        NotFoundHttpError: ``404``, the conversion is missing or another session's, or its
            result is gone.
        ResultNotReadyHttpError: ``409``, the conversion has not succeeded.
    """
    conv = await conversions_service.owned_conversion(redis, conversion_id, session)
    if conv.status is not ConversionStatus.SUCCEEDED or conv.result_file is None:
        raise ResultNotReadyHttpError
    now = now_ms()
    result = await files.get_file(redis, conv.result_file, owner=conv.owner, now=now)
    if result is None:
        raise NotFoundHttpError("Conversion")
    expires_at = min(now + ttl_seconds * 1000, result.expires_at)
    token = tokens.make(conv.id, expires_at)
    return ShareOut(url=shared_href(token), expires_at=from_ms(expires_at))


async def open_shared(redis: Redis, storage: Storage, token: str) -> Download:
    """The result a share token points to, for anyone holding it.

    Raises:
        NotFoundHttpError: ``404`` for every failure alike: a forged, malformed or expired
            token, a conversion that is gone, or a result that is deleted or expired.
    """
    now = now_ms()
    conv_id = tokens.read(token, now_ms=now)
    if conv_id is None:
        raise NotFoundHttpError("File")
    result = await _result_of(redis, conv_id, now=now)
    if result is None:
        raise NotFoundHttpError("File")
    return await files_service.download(storage, result)


async def _result_of(redis: Redis, conv_id: str, *, now: int) -> FileRecord | None:
    """The unexpired result of a succeeded conversion, whoever owns it; None otherwise."""
    [conv] = await conversions.load_conversions(redis, [conv_id])
    if conv is None or conv.status is not ConversionStatus.SUCCEEDED or conv.result_file is None:
        return None
    return await files.get_file(redis, conv.result_file, owner=conv.owner, now=now)
