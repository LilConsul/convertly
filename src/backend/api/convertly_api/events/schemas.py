"""Live progress events: what the SSE streams carry, built from stream entries or records."""

import json
from datetime import datetime
from typing import TYPE_CHECKING, Self, cast

from pydantic import BaseModel, Field, RootModel

from convertly_api.batches.schemas import BatchCountsOut
from convertly_api.common.errors import ErrorOut
from convertly_api.common.ids import from_ms
from convertly_api.conversions.schemas import (
    ConversionOut,
    ResultOut,
    StageOut,
    errors_out,
    result_out,
)
from convertly_api.files.schemas import file_href
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    BatchSummary,
    ConversionRecord,
    ConversionStatus,
    StoredError,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

# A Redis stream entry: its id and its fields.
type StreamEntry = tuple[str, dict[str, str]]


class ProgressEventOut(BaseModel):
    """The conversion moved: a new stage, step or percent, or a new place in the queue."""

    conversion_id: str = Field(examples=["c0ffee00d1ce4a5b8f6e7d8c9b0a1f2e"])
    stage: StageOut = Field(examples=["converting"])
    step: str | None = Field(examples=["encode"])
    percent: int | None = Field(ge=0, le=100, examples=[40])
    queue_position: int | None = Field(
        description="Place in the queue (1 starts next) while waiting; null otherwise.",
        ge=1,
        examples=[None],
    )
    estimated_start: datetime | None = Field(
        None,
        description="About when it starts, sent with a new queue position; null when unknown.",
        examples=[None],
    )
    batch_id: str | None = Field(
        description="The batch this conversion is an item of; null for a single conversion.",
        examples=[None],
    )


class DoneEventOut(BaseModel):
    """The conversion ended; nothing follows for it."""

    conversion_id: str = Field(examples=["c0ffee00d1ce4a5b8f6e7d8c9b0a1f2e"])
    status: ConversionStatus = Field(examples=["succeeded"])
    result: ResultOut | None = Field(
        examples=[
            {
                "file_id": "b7e1a9c2d4f64e0a9c3b5d7f1a2e4c6b",
                "href": file_href("b7e1a9c2d4f64e0a9c3b5d7f1a2e4c6b"),
            }
        ]
    )
    errors: list[ErrorOut] = Field(examples=[[]])
    batch_id: str | None = Field(
        description="The batch this conversion is an item of; null for a single conversion.",
        examples=[None],
    )


class SnapshotOut(BaseModel):
    """Where the session's conversions stand when a stream starts."""

    items: list[ConversionOut]


class BatchEventOut(BaseModel):
    """Where a batch's items stand: sent when its counts change, and as its stream's snapshot."""

    batch_id: str = Field(examples=["ba7c4e1d9e4a4b6f8a7d5c0e1b2a3c4d"])
    status: BatchStatus = Field(examples=["in_progress"])
    counts: BatchCountsOut
    percent: int = Field(ge=0, le=100, examples=[38])

    @classmethod
    def of(cls, record: BatchRecord, summary: BatchSummary) -> Self:
        return cls(
            batch_id=record.id,
            status=record.status,
            counts=BatchCountsOut.of(summary),
            percent=summary.percent,
        )


class BatchDoneEventOut(BaseModel):
    """The batch ended; nothing follows for it.

    Sent as `done` on the batch's own stream and as `batch_done` on the session's.
    """

    batch_id: str = Field(examples=["ba7c4e1d9e4a4b6f8a7d5c0e1b2a3c4d"])
    status: BatchStatus = Field(examples=["partially_succeeded"])


type AnyEventOut = ProgressEventOut | DoneEventOut | BatchEventOut | BatchDoneEventOut


class EventOut(
    RootModel[SnapshotOut | ProgressEventOut | DoneEventOut | BatchEventOut | BatchDoneEventOut]
):
    """The `data` of one Server-Sent Event; the SSE `event:` field names which one it is.

    `snapshot` (`SnapshotOut`, with `retry: 3000`; `BatchEventOut` on a batch's stream) comes
    first, unless a `Last-Event-ID` the stream still holds resumes it right after that event;
    then, each with the `id:` to resume from: `progress` (`ProgressEventOut`) and `done`
    (`DoneEventOut`) of conversions, `batch` (`BatchEventOut`) when a batch's counts change, and
    a batch's end: `done` (`BatchDoneEventOut`) on its own stream, `batch_done` on the session's.
    Upload progress is not here: the browser measures it while it sends the file.
    """


def _time(value: str | None) -> datetime | None:
    ms = _int(value)
    return None if ms is None else from_ms(ms)


def _int(value: str | None) -> int | None:
    return int(value) if bool(value) else None


def event_of(fields: Mapping[str, str]) -> AnyEventOut:
    """The event a stream entry's fields describe; `ValueError` for an unknown kind.

    A `done` with a `batch_id` and no `conversion_id` is a batch's end (its own stream).
    """
    match fields.get("event"):
        case "progress":
            return _progress_of(fields)
        case "done" if "conversion_id" in fields:
            return _done_of_fields(fields)
        case "done" | "batch_done":
            return BatchDoneEventOut(
                batch_id=fields["batch_id"], status=BatchStatus(fields["status"])
            )
        case "batch":
            summary = BatchSummary.model_validate_json(fields["summary"])
            return BatchEventOut(
                batch_id=fields["batch_id"],
                status=BatchStatus(fields["status"]),
                counts=BatchCountsOut.of(summary),
                percent=summary.percent,
            )
        case other:
            raise ValueError(f"unknown event {other!r}")


def _progress_of(fields: Mapping[str, str]) -> ProgressEventOut:
    return ProgressEventOut(
        conversion_id=fields["conversion_id"],
        stage=StageOut(fields.get("stage") or StageOut.QUEUED),
        step=fields.get("step") or None,
        percent=_int(fields.get("percent")),
        queue_position=_int(fields.get("queue_position")),
        estimated_start=_time(fields.get("estimated_start")),
        batch_id=fields.get("batch_id") or None,
    )


def _done_of_fields(fields: Mapping[str, str]) -> DoneEventOut:
    stored = cast("list[StoredError]", json.loads(fields.get("errors") or "[]"))
    return DoneEventOut(
        conversion_id=fields["conversion_id"],
        status=ConversionStatus(fields["status"]),
        result=result_out(fields.get("result_file") or None),
        errors=errors_out(stored),
        batch_id=fields.get("batch_id") or None,
    )


def done_of(record: ConversionRecord) -> DoneEventOut:
    """The `done` event of a finished conversion, for a client that connects after it ended."""
    return DoneEventOut(
        conversion_id=record.id,
        status=record.status,
        result=result_out(record.result_file),
        errors=errors_out(record.errors),
        batch_id=record.batch,
    )
