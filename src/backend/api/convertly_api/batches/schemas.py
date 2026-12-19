"""Request and response models of the batch endpoints, and their hrefs."""

from datetime import datetime
from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator
from starlette.datastructures import URL

from convertly_api.common.errors import ErrorCode, missing_tool_message
from convertly_api.common.ids import from_ms
from convertly_api.common.pagination import Page, Window
from convertly_api.common.urls import API_V1
from convertly_api.conversions.schemas import ConversionOut
from convertly_core.errors import BatchErrorCode, SkipCode, UnpackErrorCode
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    BatchSummary,
    ConversionRecord,
    FailedPair,
    UnpackError,
)

BATCHES_HREF: Final = f"{API_V1}/batches"
# How many items `BatchOut` holds; the rest are on `GET /batches/{id}/items`.
FIRST_PAGE: Final = 50


def batch_href(batch_id: str) -> str:
    return f"{BATCHES_HREF}/{batch_id}"


def items_href(batch_id: str) -> str:
    return f"{batch_href(batch_id)}/items"


def archive_href(batch_id: str) -> str:
    return f"{batch_href(batch_id)}/archive"


class BatchItemIn(BaseModel):
    """One file of a batch; `targets` and `options` replace the batch's defaults when given."""

    model_config = ConfigDict(extra="forbid")

    file_id: str = Field(min_length=1, examples=["3f2b8c1d9e4a4b6f8a7d5c0e1b2a3c4d"])
    targets: list[str] | None = Field(None, min_length=1, examples=[["avif"]])
    options: dict[str, JsonValue] | None = Field(None, repr=False, examples=[{"quality": 60}])


class BatchIn(BaseModel):
    """Convert several uploaded files; each (file, target) pair is one item.

    Give `file_ids` with shared `targets` and `options`, or `items` with their own,
    or `archive_file_id` to unpack a zip and convert all entries to `targets`.
    """

    model_config = ConfigDict(extra="forbid")

    file_ids: list[str] | None = Field(
        None,
        min_length=1,
        description="Files uploaded in this session; each converts to every target.",
        examples=[["3f2b8c1d9e4a4b6f8a7d5c0e1b2a3c4d", "b7e1a9c2d4f64e0a9c3b5d7f1a2e4c6b"]],
    )
    items: list[BatchItemIn] | None = Field(
        None,
        min_length=1,
        description="Files with their own `targets` or `options`; instead of `file_ids`.",
        examples=[None],
    )
    archive_file_id: str | None = Field(
        None,
        min_length=1,
        description="A zip file to unpack; each entry converts to every `target`.",
        examples=[None],
    )
    targets: list[str] | None = Field(
        None,
        min_length=1,
        description='Default target formats, e.g. ["webp"]; required with `file_ids` or `archive_file_id`.',
        examples=[["webp"]],
    )
    options: dict[str, JsonValue] | None = Field(
        None,
        repr=False,
        description="Default converter options. Use password to unlock PDF inputs, including PDFs inside a ZIP.",
        examples=[{"quality": 80}],
    )

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        sources = sum(x is not None for x in (self.file_ids, self.items, self.archive_file_id))
        if sources != 1:
            raise ValueError("Give exactly one of `file_ids`, `items` and `archive_file_id`.")
        if self.file_ids is not None and self.targets is None:
            raise ValueError("`targets` is required with `file_ids`.")
        if self.archive_file_id is not None and self.targets is None:
            raise ValueError("`targets` is required with `archive_file_id`.")
        return self


class BatchCountsOut(BaseModel):
    """How many items are where."""

    total: int = Field(ge=0, examples=[50])
    held: int = Field(ge=0, description="Waiting for a free slot in the session.", examples=[30])
    queued: int = Field(ge=0, examples=[0])
    running: int = Field(ge=0, examples=[10])
    succeeded: int = Field(ge=0, examples=[9])
    failed: int = Field(
        ge=0, description="Failed, or gone (expired) before the batch ended.", examples=[1]
    )
    cancelled: int = Field(ge=0, examples=[0])
    skipped: int = Field(
        ge=0,
        description="Pairs not converted because they need no conversion or none exists; "
        "never a failure.",
        examples=[0],
    )

    @classmethod
    def of(cls, summary: BatchSummary) -> Self:
        return cls.model_validate(summary.model_dump(exclude={"percent"}))


def _maybe(ms: int | None) -> datetime | None:
    return None if ms is None else from_ms(ms)


class BatchSkippedOut(BaseModel):
    """A requested (file, target) pair that is not converted, and why."""

    file_id: str = Field(examples=["3f2b8c1d9e4a4b6f8a7d5c0e1b2a3c4d"])
    target: str = Field(examples=["png"])
    code: Literal[SkipCode.SAME_FORMAT, SkipCode.UNSUPPORTED] = Field(
        description="`same_format` (the file already is the target) or `unsupported`.",
        examples=["same_format"],
    )
    message: str = Field(examples=["already png"])


class BatchFailedPairOut(BaseModel):
    """A requested (file, target) pair that could not start, and why."""

    file_id: str = Field(examples=["3f2b8c1d9e4a4b6f8a7d5c0e1b2a3c4d"])
    target: str = Field(examples=["mp4"])
    code: Literal[ErrorCode.MISSING_TOOL] = Field(
        description="`missing_tool`: no live worker can run its converter.",
        examples=[ErrorCode.MISSING_TOOL],
    )
    message: str = Field(examples=[missing_tool_message("ffmpeg")])

    @classmethod
    def of(cls, pair: FailedPair) -> Self:
        return cls(
            file_id=pair["file_id"],
            target=pair["target"],
            code=ErrorCode.MISSING_TOOL,
            message=missing_tool_message(pair["converter"]),
        )


class BatchUnpackErrorOut(BaseModel):
    """A zip entry that could not become a file of the batch, and why."""

    entry: str = Field(
        description="The zip entry path that could not be used.",
        examples=["photos/broken.dat"],
    )
    code: UnpackErrorCode = Field(
        description=(
            "Why the entry was not used (`skipped`: a link or encrypted entry; "
            "`unknown_format`: not a format convertly knows; `storage_quota_exceeded`)."
        ),
        examples=["skipped"],
    )
    message: str = Field(examples=["photos/link.jpg is a symbolic link"])

    @classmethod
    def of(cls, error: UnpackError) -> Self:
        return cls.model_validate(dict(error))


class BatchErrorOut(BaseModel):
    """Why the whole batch failed (zip_unsafe, zip_too_large, timeout, ...)."""

    code: BatchErrorCode = Field(
        description="Batch-level failure code.",
        examples=["zip_too_large"],
    )
    message: str = Field(examples=["The zip archive would unpack to too many bytes."])


class BatchSummaryOut(BaseModel):
    """A batch and where its items stand."""

    id: str = Field(examples=["ba7c4e1d9e4a4b6f8a7d5c0e1b2a3c4d"])
    href: str = Field(examples=[batch_href("ba7c4e1d9e4a4b6f8a7d5c0e1b2a3c4d")])
    status: BatchStatus = Field(
        description="`unpacking` while the worker unpacks the zip, `in_progress` until every "
        "item finished, then `succeeded`, `partially_succeeded`, `failed` or `cancelled`.",
        examples=["in_progress"],
    )
    counts: BatchCountsOut
    percent: int = Field(
        ge=0,
        le=100,
        description="Mean of the items' percents; a finished item counts 100.",
        examples=[38],
    )
    archive: str | None = Field(
        description="Every succeeded result as one zip, once the batch ended with at least one.",
        examples=[None],
    )
    skipped: list[BatchSkippedOut] = Field(
        description="Pairs not converted, as the CLI skips them; the rest of the batch runs.",
        examples=[[]],
    )
    failed: list[BatchFailedPairOut] = Field(
        description="Pairs that could not start (counted in `counts.failed`), as a failed "
        "item in the CLI; the rest of the batch runs.",
        examples=[[]],
    )
    unpack_errors: list[BatchUnpackErrorOut] = Field(
        default_factory=list,
        description="Zip entries that could not become batch items.",
        examples=[[]],
    )
    error: BatchErrorOut | None = Field(
        None,
        description="Why the whole batch failed (zip_unsafe, zip_too_large, timeout, ...).",
        examples=[None],
    )
    created_at: datetime = Field(examples=["2026-12-10T10:00:00Z"])
    finished_at: datetime | None = Field(examples=[None])
    expires_at: datetime | None = Field(
        description="When the batch is deleted: with its last item, once it ended.",
        examples=[None],
    )

    @classmethod
    def of(cls, record: BatchRecord, summary: BatchSummary) -> Self:
        ready = record.status.finished and summary.succeeded > 0
        return cls(
            id=record.id,
            href=batch_href(record.id),
            status=record.status,
            counts=BatchCountsOut.of(summary),
            percent=summary.percent,
            archive=archive_href(record.id) if ready else None,
            skipped=[BatchSkippedOut.model_validate(pair) for pair in record.skipped],
            failed=[BatchFailedPairOut.of(pair) for pair in record.failed],
            unpack_errors=[BatchUnpackErrorOut.of(e) for e in record.unpack_errors],
            error=BatchErrorOut.model_validate(record.error) if record.error else None,
            created_at=from_ms(record.created_at),
            finished_at=_maybe(record.finished_at),
            expires_at=_maybe(record.expires_at),
        )


class BatchItemsOut(Page[ConversionOut]):
    """One page of a batch's items, in the order they were submitted."""

    items: list[ConversionOut] = Field(description="The batch's items, in submit order.")


class BatchOut(BatchSummaryOut):
    """A batch, where its items stand, and the first page of its items."""

    items: BatchItemsOut

    @classmethod
    def with_items(
        cls,
        record: BatchRecord,
        summary: BatchSummary,
        window: Window[ConversionRecord],
        *,
        limit: int = FIRST_PAGE,
    ) -> Self:
        page = BatchItemsOut.of(
            [ConversionOut.of(item, in_batch=record.id) for item in window.items],
            url=URL(items_href(record.id)),
            limit=limit,
            next_start=window.next,
            prev_start=window.prev,
        )
        return cls(**BatchSummaryOut.of(record, summary).model_dump(), items=page)


class BatchListOut(Page[BatchSummaryOut]):
    """One page of this session's batches."""

    items: list[BatchSummaryOut] = Field(description="This session's batches, newest first.")
