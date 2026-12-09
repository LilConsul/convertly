"""Live progress over Server-Sent Events: the session's conversions, or one conversion.

FastAPI's `EventSourceResponse` pings idle streams every 15 s and turns off proxy buffering.
"""

from collections.abc import AsyncIterator  # noqa: TC003 - FastAPI reads endpoint annotations
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, Header
from fastapi.sse import EventSourceResponse, ServerSentEvent

from convertly_api.common.dependencies import ReaderDep, RedisDep
from convertly_api.common.errors import ErrorResponseOut
from convertly_api.conversions.service import owned_conversion
from convertly_api.events import service
from convertly_api.events.schemas import DoneEventOut, ProgressEventOut, SnapshotOut
from convertly_api.sessions.dependencies import OptionalSessionDep, SessionDep
from convertly_core.infra.records import ConversionRecord  # noqa: TC001 - read by FastAPI

router = APIRouter(tags=["events"])

_EVENTS: Final = (
    "Server-Sent Events. `snapshot` (`SnapshotOut`, with `retry: 3000`) first, unless a "
    "`Last-Event-ID` the stream still holds resumes it right after that event; then `progress` "
    "(`ProgressEventOut`) and `done` (`DoneEventOut`) as they happen, each with the `id:` to "
    "resume from. Upload progress is not here: the browser measures it while it sends the file."
)


def _error(description: str) -> dict[str, Any]:
    """An error response: JSON, not the route's `text/event-stream` (where `model` would put it)."""
    schema = {"$ref": f"#/components/schemas/{ErrorResponseOut.__name__}"}
    return {"description": description, "content": {"application/json": {"schema": schema}}}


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


def _responses(description: str) -> dict[int | str, dict[str, Any]]:
    return {
        200: {
            "model": SnapshotOut | ProgressEventOut | DoneEventOut,
            "description": f"{description} {_EVENTS}",
        },
        401: _error("Session expired or invalid"),
        500: _error("Unexpected error"),
    }


async def _owned(
    conversion_id: str, session: OptionalSessionDep, redis: RedisDep
) -> ConversionRecord:
    """The session's conversion, checked before the stream starts so a miss is a plain ``404``."""
    return await owned_conversion(redis, conversion_id, session)


@router.get("/events", response_class=EventSourceResponse, responses=_responses("Stays open."))
async def session_events(
    session: SessionDep,
    redis: RedisDep,
    reader: ReaderDep,
    last_event_id: LastEventIdHeader = None,
) -> AsyncIterator[ServerSentEvent]:
    """Live progress of every conversion of this session; creates a session when there is none.

    The snapshot holds the same conversions as `GET /conversions` (the newest 100, finished ones
    included); each `progress` and `done` names its `conversion_id`.
    """
    async for event in service.session_events(redis, reader, session.owner, last_event_id):
        yield event


@router.get(
    "/conversions/{conversion_id}/events",
    response_class=EventSourceResponse,
    responses={
        **_responses("Ends after `done`."),
        404: _error("No such conversion in this session"),
    },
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
