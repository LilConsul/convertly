"""Live progress events: what the SSE streams carry, built from stream entries or records."""

import json
from typing import TYPE_CHECKING, cast

from pydantic import BaseModel, ConfigDict, Field, RootModel

from convertly_api.common.errors import ErrorOut
from convertly_api.conversions.schemas import (
    CONVERSION_EXAMPLE,
    ConversionOut,
    ResultOut,
    StageOut,
    errors_out,
    result_out,
)
from convertly_core.infra.records import ConversionRecord, ConversionStatus, StoredError

if TYPE_CHECKING:
    from collections.abc import Mapping

# A Redis stream entry: its id and its fields.
type StreamEntry = tuple[str, dict[str, str]]


class ProgressEventOut(BaseModel):
    """The conversion moved: a new stage, step or percent, or a new place in the queue."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "conversion_id": "c0ffee00d1ce4a5b8f6e7d8c9b0a1f2e",
                    "stage": "converting",
                    "step": "encode",
                    "percent": 40,
                    "queue_position": None,
                }
            ]
        }
    )

    conversion_id: str
    stage: StageOut
    step: str | None
    percent: int | None = Field(ge=0, le=100)
    queue_position: int | None = Field(
        description="Place in the queue (1 starts next) while waiting; null otherwise.", ge=1
    )


class DoneEventOut(BaseModel):
    """The conversion ended; nothing follows for it."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "conversion_id": "c0ffee00d1ce4a5b8f6e7d8c9b0a1f2e",
                    "status": "succeeded",
                    "result": {
                        "file_id": "b7e1a9c2d4f64e0a9c3b5d7f1a2e4c6b",
                        "href": "/api/v1/files/b7e1a9c2d4f64e0a9c3b5d7f1a2e4c6b",
                    },
                    "errors": [],
                }
            ]
        }
    )

    conversion_id: str
    status: ConversionStatus
    result: ResultOut | None
    errors: list[ErrorOut]


class SnapshotOut(BaseModel):
    """Where the session's conversions stand when a stream starts."""

    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [CONVERSION_EXAMPLE]}]})

    items: list[ConversionOut]


class EventOut(RootModel[SnapshotOut | ProgressEventOut | DoneEventOut]):
    """The `data` of one Server-Sent Event; the SSE `event:` field names which one it is.

    `snapshot` (`SnapshotOut`, with `retry: 3000`) comes first, unless a `Last-Event-ID` the
    stream still holds resumes it right after that event; then `progress` (`ProgressEventOut`)
    and `done` (`DoneEventOut`) as they happen, each with the `id:` to resume from. Upload
    progress is not here: the browser measures it while it sends the file.
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "conversion_id": "c0ffee00d1ce4a5b8f6e7d8c9b0a1f2e",
                    "stage": "converting",
                    "step": "encode",
                    "percent": 40,
                    "queue_position": None,
                }
            ]
        }
    )


def _int(value: str | None) -> int | None:
    return int(value) if bool(value) else None


def event_of(fields: Mapping[str, str]) -> ProgressEventOut | DoneEventOut:
    """The event a stream entry's fields describe; `ValueError` for an unknown kind."""
    match fields.get("event"):
        case "progress":
            return _progress_of(fields)
        case "done":
            return _done_of_fields(fields)
        case other:
            raise ValueError(f"unknown event {other!r}")


def _progress_of(fields: Mapping[str, str]) -> ProgressEventOut:
    return ProgressEventOut(
        conversion_id=fields["conversion_id"],
        stage=StageOut(fields.get("stage") or StageOut.QUEUED),
        step=fields.get("step") or None,
        percent=_int(fields.get("percent")),
        queue_position=_int(fields.get("queue_position")),
    )


def _done_of_fields(fields: Mapping[str, str]) -> DoneEventOut:
    stored = cast("list[StoredError]", json.loads(fields.get("errors") or "[]"))
    return DoneEventOut(
        conversion_id=fields["conversion_id"],
        status=ConversionStatus(fields["status"]),
        result=result_out(fields.get("result_file") or None),
        errors=errors_out(stored),
    )


def done_of(record: ConversionRecord) -> DoneEventOut:
    """The `done` event of a finished conversion, for a client that connects after it ended."""
    return DoneEventOut(
        conversion_id=record.id,
        status=record.status,
        result=result_out(record.result_file),
        errors=errors_out(record.errors),
    )
