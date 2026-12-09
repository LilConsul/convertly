"""Request and response models of the conversion endpoints."""

from datetime import datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from convertly_api.common.errors import ErrorOut, core_error_code, error_out
from convertly_api.common.ids import from_ms
from convertly_api.files.schemas import file_href
from convertly_core.infra.records import ConversionRecord, ConversionStatus


def conversion_href(conv_id: str) -> str:
    return f"/api/v1/conversions/{conv_id}"


class ConversionIn(BaseModel):
    """Convert an uploaded file."""

    model_config = ConfigDict(extra="forbid")

    file_id: str = Field(min_length=1, description="Id of a file uploaded in this session.")
    targets: list[str] = Field(
        min_length=1, description='Target formats, e.g. ["webp"]. One target for now.'
    )
    options: dict[str, JsonValue] = Field(
        default_factory=dict, description="Converter options, validated before queuing."
    )


class ProgressOut(BaseModel):
    stage: str = Field(description='Current step, e.g. "encode".')
    percent: int = Field(ge=0, le=100)


class QueueOut(BaseModel):
    name: str = Field(description='Queue the conversion runs on, e.g. "fast".')
    position: int | None = Field(
        description="Place in the queue (1 starts next) while waiting; null once started, "
        "and until the scheduler has placed it.",
        ge=1,
    )


class SourceOut(BaseModel):
    file_id: str
    format: str


class ResultOut(BaseModel):
    file_id: str
    href: str = Field(description="The result file; download from `{href}/content`.")


def _maybe(ms: int | None) -> datetime | None:
    return None if ms is None else from_ms(ms)


class ConversionOut(BaseModel):
    """A conversion and where it is."""

    id: str
    href: str
    status: ConversionStatus
    attempts: int = Field(
        description="How often the conversion has started; above 1 after a retry.", ge=0
    )
    cancel_requested: bool = Field(
        description="A cancel was requested while it ran; its worker stops it soon, and then "
        "`status` is `cancelled`."
    )
    progress: ProgressOut | None
    queue: QueueOut
    source: SourceOut
    target: str
    converter: str
    options: dict[str, JsonValue]
    result: ResultOut | None
    errors: list[ErrorOut] = Field(description="Why it failed, in the standard error model.")
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    expires_at: datetime

    @classmethod
    def of(cls, record: ConversionRecord) -> Self:
        progress = (
            None
            if record.stage is None
            else ProgressOut(stage=record.stage, percent=record.percent or 0)
        )
        result = (
            None
            if record.result_file is None
            else ResultOut(file_id=record.result_file, href=file_href(record.result_file))
        )
        return cls(
            id=record.id,
            href=conversion_href(record.id),
            status=record.status,
            attempts=record.attempts,
            cancel_requested=record.cancel,
            progress=progress,
            queue=QueueOut(name=record.queue, position=record.queue_position),
            source=SourceOut(file_id=record.source_file, format=record.source_format),
            target=record.target,
            converter=record.converter,
            options=record.options,
            result=result,
            errors=[error_out(core_error_code(e["code"]), e["message"]) for e in record.errors],
            created_at=from_ms(record.created_at),
            started_at=_maybe(record.started_at),
            finished_at=_maybe(record.finished_at),
            expires_at=from_ms(record.expires_at),
        )


class ConversionListOut(BaseModel):
    items: list[ConversionOut] = Field(description="This session's conversions, newest first.")
