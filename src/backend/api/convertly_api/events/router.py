"""Live progress over Server-Sent Events: the session's conversions, or one conversion.

FastAPI's `EventSourceResponse` pings idle streams every 15 s and turns off proxy buffering.
"""

from collections.abc import AsyncIterator  # noqa: TC003 - FastAPI reads endpoint annotations
from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header
from fastapi.sse import EventSourceResponse, ServerSentEvent

from convertly_api.batches.service import owned_batch
from convertly_api.common.dependencies import ReaderDep, RedisDep
from convertly_api.common.errors import NotFoundHttpError, SessionExpiredHttpError, error_responses
from convertly_api.conversions.service import owned_conversion
from convertly_api.events import service
from convertly_api.events.schemas import EventOut
from convertly_api.sessions.dependencies import OptionalSessionDep, SessionDep
from convertly_core.infra.records import (  # noqa: TC001 - read by FastAPI
    BatchRecord,
    ConversionRecord,
)

router = APIRouter(tags=["events"])

# FastAPI documents no schema for a stream of `ServerSentEvent`s; this names the `data` model.
_EVENTS: Final = {HTTPStatus.OK: {"model": EventOut}}


type LastEventIdHeader = Annotated[
    str | None,
    Header(
        alias="Last-Event-ID",
        description=(
            "The `id:` of the last event received; `EventSource` sends it when it reconnects. "
            "An id the stream no longer holds (or not an id) gets a new `snapshot`."
        ),
    ),
]


async def _owned(
    conversion_id: str, session: OptionalSessionDep, redis: RedisDep
) -> ConversionRecord:
    """The session's conversion, checked before the stream starts so a miss is a plain ``404``."""
    return await owned_conversion(redis, conversion_id, session)


async def _owned_batch(batch_id: str, session: OptionalSessionDep, redis: RedisDep) -> BatchRecord:
    """The session's batch, checked before the stream starts so a miss is a plain ``404``."""
    return await owned_batch(redis, batch_id, session)


@router.get(
    "/events",
    response_class=EventSourceResponse,
    response_description="Server-Sent Events; the stream stays open.",
    responses={**_EVENTS, **error_responses(SessionExpiredHttpError)},
)
async def session_events(
    session: SessionDep,
    redis: RedisDep,
    reader: ReaderDep,
    last_event_id: LastEventIdHeader = None,
) -> AsyncIterator[ServerSentEvent]:
    """Live progress of every conversion of this session; creates a session when there is none.

    The snapshot holds the same conversions as `GET /conversions` (the newest 100, finished ones
    included); each `progress` and `done` names its `conversion_id`. Batches add `batch` (their
    counts changed) and `batch_done`, each naming its `batch_id`.
    """
    async for event in service.session_events(redis, reader, session.owner, last_event_id):
        yield event


@router.get(
    "/conversions/{conversion_id}/events",
    response_class=EventSourceResponse,
    response_description="Server-Sent Events; the stream ends after `done`.",
    responses={**_EVENTS, **error_responses(SessionExpiredHttpError, NotFoundHttpError)},
)
async def conversion_events(
    record: Annotated[ConversionRecord, Depends(_owned)],
    redis: RedisDep,
    reader: ReaderDep,
    last_event_id: LastEventIdHeader = None,
) -> AsyncIterator[ServerSentEvent]:
    """Live progress of one conversion, up to its `done`.

    A finished conversion gets its snapshot and then `done` at once, even after its events expired.
    """
    async for event in service.conversion_events(redis, reader, record, last_event_id):
        yield event


@router.get(
    "/batches/{batch_id}/events",
    response_class=EventSourceResponse,
    response_description="Server-Sent Events; the stream ends after `done`.",
    responses={**_EVENTS, **error_responses(SessionExpiredHttpError, NotFoundHttpError)},
)
async def batch_events(
    record: Annotated[BatchRecord, Depends(_owned_batch)],
    redis: RedisDep,
    reader: ReaderDep,
    last_event_id: LastEventIdHeader = None,
) -> AsyncIterator[ServerSentEvent]:
    """A batch's combined progress, up to its `done`.

    The snapshot and each `batch` event hold its counts and percent; each file's own progress
    is on the session's stream (`GET /events`), tagged with `batch_id`.
    """
    async for event in service.batch_events(redis, reader, record, last_event_id):
        yield event
