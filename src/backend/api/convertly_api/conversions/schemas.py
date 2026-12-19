"""Request and response models of the conversion endpoints, their query and their hrefs."""

from datetime import datetime
from enum import StrEnum
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator
from pydantic_core import PydanticCustomError

from convertly_api.common.errors import ErrorOut, core_error_code, error_out
from convertly_api.common.filtering import FilterQuery
from convertly_api.common.ids import from_ms
from convertly_api.common.pagination import Page, PageQuery
from convertly_api.common.urls import API_V1
from convertly_api.files.schemas import file_href
from convertly_core.formats import normalize_format
from convertly_core.framework import Report
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    ProgressStage,
    StoredError,
)

CONVERSIONS_HREF: Final = f"{API_V1}/conversions"


def conversion_href(conv_id: str) -> str:
    return f"{CONVERSIONS_HREF}/{conv_id}"


class ConversionIn(BaseModel):
    """Convert an uploaded file to one target, or to several as a batch."""

    model_config = ConfigDict(extra="forbid")

    file_id: str = Field(
        min_length=1,
        description="Id of a file uploaded in this session.",
        examples=["3f2b8c1d9e4a4b6f8a7d5c0e1b2a3c4d"],
    )
    targets: list[str] = Field(
        min_length=1,
        description=(
            'Target formats, e.g. ["webp"]. Several make a batch, one item per target: the '
            "answer is that batch, as from `POST /batches`."
        ),
        examples=[["webp"]],
    )
    options: dict[str, JsonValue] = Field(
        default_factory=dict,
        repr=False,
        description="Converter options, validated before queuing. Use password to open an encrypted PDF.",
        examples=[{"quality": 80}],
    )


class StageOut(StrEnum):
    """Where a conversion is: a stage while it is unfinished, its status once it ended."""

    HELD = "held"
    QUEUED = "queued"
    CONVERTING = "converting"
    PACKAGING = "packaging"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ProgressOut(BaseModel):
    stage: StageOut = Field(
        description="`held` (a batch item waiting for a free slot), `queued`, `converting` or "
        "`packaging` while unfinished; the final "
        "`succeeded`, `failed` or `cancelled` once it ended.",
        examples=["converting"],
    )
    step: str | None = Field(
        description='What the converter is doing, e.g. "encode", if known. A `failed` or '
        "`cancelled` conversion keeps the last step it reported.",
        examples=["encode"],
    )
    percent: int | None = Field(
        description="0-100 once the conversion runs; null while queued. 100 once `succeeded`; "
        "a `failed` or `cancelled` conversion keeps the last percent it reported (null if it "
        "never ran).",
        ge=0,
        le=100,
        examples=[40],
    )

    @classmethod
    def of(cls, record: ConversionRecord) -> Self:
        if not record.status.finished:
            stage = ProgressStage.QUEUED if record.stage is None else record.stage
            return cls(stage=StageOut(stage), step=record.step, percent=record.percent)
        percent = 100 if record.status is ConversionStatus.SUCCEEDED else record.percent
        return cls(stage=StageOut(record.status), step=record.step, percent=percent)


class QueueOut(BaseModel):
    name: str = Field(description='Queue the conversion runs on, e.g. "fast".', examples=["fast"])
    position: int | None = Field(
        description="Place in the queue (1 starts next) while waiting; null once started, "
        "and until the scheduler has placed it.",
        ge=1,
        examples=[None],
    )
    estimated_start: datetime | None = Field(
        description="About when it starts, while waiting; null once started, and while it "
        "cannot be told (not placed yet, no worker serves the queue, no job ran yet).",
        examples=[None],
    )


class SourceOut(BaseModel):
    file_id: str = Field(examples=["3f2b8c1d9e4a4b6f8a7d5c0e1b2a3c4d"])
    format: str = Field(examples=["png"])


class ResultOut(BaseModel):
    file_id: str = Field(examples=["b7e1a9c2d4f64e0a9c3b5d7f1a2e4c6b"])
    href: str = Field(
        description="The result file; download from `{href}/content`.",
        examples=[file_href("b7e1a9c2d4f64e0a9c3b5d7f1a2e4c6b")],
    )


def result_out(result_file: str | None) -> ResultOut | None:
    return (
        None if result_file is None else ResultOut(file_id=result_file, href=file_href(result_file))
    )


def errors_out(errors: list[StoredError]) -> list[ErrorOut]:
    return [error_out(core_error_code(e["code"]), e["message"]) for e in errors]


def _maybe(ms: int | None) -> datetime | None:
    return None if ms is None else from_ms(ms)


class ConversionOut(BaseModel):
    """A conversion and where it is."""

    id: str = Field(examples=["c0ffee00d1ce4a5b8f6e7d8c9b0a1f2e"])
    href: str = Field(examples=[f"{CONVERSIONS_HREF}/c0ffee00d1ce4a5b8f6e7d8c9b0a1f2e"])
    status: ConversionStatus = Field(examples=["in_progress"])
    attempts: int = Field(
        description="How often the conversion has started; above 1 after a retry.",
        ge=0,
        examples=[1],
    )
    cancel_requested: bool = Field(
        description="A cancel was requested while it ran; its worker stops it soon, and then "
        "`status` is `cancelled`.",
        examples=[False],
    )
    progress: ProgressOut
    queue: QueueOut
    source: SourceOut
    target: str = Field(examples=["webp"])
    converter: str = Field(examples=["image"])
    options: dict[str, JsonValue] = Field(
        description="The submitted converter options with any secrets omitted.",
        examples=[{"quality": 80}],
    )
    result: ResultOut | None = Field(examples=[None])
    errors: list[ErrorOut] = Field(
        description="Why it failed, in the standard error model.", examples=[[]]
    )
    report: Report | None = Field(
        description="What the converter reports about the result, e.g. a WebP's savings and "
        "SSIM; null when it reports nothing.",
        examples=[None],
    )
    created_at: datetime = Field(examples=["2026-12-10T10:00:00Z"])
    started_at: datetime | None = Field(examples=["2026-12-10T10:00:01Z"])
    finished_at: datetime | None = Field(examples=[None])
    expires_at: datetime = Field(
        description="When it is deleted with its result: until it finishes, the time set at "
        "submit; once finished, `FILE_TTL_SECONDS` after `finished_at`.",
        examples=["2026-12-11T10:00:00Z"],
    )
    trace: str | None = Field(
        description="The request id (`X-Request-ID`) of the submit, to follow it through the "
        "logs; null for conversions stored before it was recorded.",
        examples=["8f14e45f-ceea-467f-a8c5-5c5e7b5a1e9d"],
    )
    batch_id: str | None = Field(
        description="The batch this conversion is an item of; null for a single conversion. "
        "On a batch's own pages it is that batch, also for an earlier conversion the batch "
        "reused; elsewhere, the batch that created it.",
        examples=[None],
    )

    @classmethod
    def of(cls, record: ConversionRecord, *, in_batch: str | None = None) -> Self:
        """`record` as returned; `in_batch` is the batch whose page lists it, if any."""
        return cls(
            id=record.id,
            href=conversion_href(record.id),
            status=record.status,
            attempts=record.attempts,
            cancel_requested=record.cancel,
            progress=ProgressOut.of(record),
            queue=QueueOut(
                name=record.queue,
                position=record.queue_position,
                estimated_start=_maybe(record.estimated_start),
            ),
            source=SourceOut(file_id=record.source_file, format=record.source_format),
            target=record.target,
            converter=record.converter,
            options=record.options,
            result=result_out(record.result_file),
            errors=errors_out(record.errors),
            report=record.report,
            created_at=from_ms(record.created_at),
            started_at=_maybe(record.started_at),
            finished_at=_maybe(record.finished_at),
            expires_at=from_ms(record.expires_at),
            trace=record.request_id,
            batch_id=record.batch if in_batch is None else in_batch,
        )


class ConversionFilters(FilterQuery):
    """Which of the session's conversions a list holds."""

    status: list[ConversionStatus] | None = Field(
        None, description="Only conversions with one of these statuses; may repeat."
    )
    target: list[str] | None = Field(
        None, description='Only conversions to one of these formats, e.g. "webp"; may repeat.'
    )

    @field_validator("target")
    @classmethod
    def _known_targets(cls, targets: list[str] | None) -> list[str] | None:
        """Canonical format names: aliases and any case match, as at submit."""
        if targets is None:
            return None
        known: list[str] = []
        unknown: list[str] = []
        for target in targets:
            try:
                known.append(normalize_format(target))
            except ValueError:
                unknown.append(target)
        if unknown:
            raise PydanticCustomError(
                "unknown_target",
                "Unknown target format: {unknown}",
                {"unknown": ", ".join(sorted(set(unknown)))},
            )
        return known


class ConversionListQuery(PageQuery, ConversionFilters):
    """The query of `GET /conversions`: the page and its filters."""


class ConversionListOut(Page[ConversionOut]):
    """One page of this session's conversions."""

    items: list[ConversionOut] = Field(
        description="This session's conversions that match the filters, newest first."
    )
