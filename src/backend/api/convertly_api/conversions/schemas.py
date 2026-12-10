"""Request and response models of the conversion endpoints, their hrefs and page tokens."""

import base64
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Final, Self
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from convertly_api.common.errors import (
    ErrorOut,
    InvalidPageTokenHttpError,
    core_error_code,
    error_out,
)
from convertly_api.common.ids import from_ms
from convertly_api.files.schemas import file_href
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    ProgressStage,
    StoredError,
)

if TYPE_CHECKING:
    from collections.abc import Set

CONVERSIONS_HREF: Final = "/api/v1/conversions"


def conversion_href(conv_id: str) -> str:
    return f"{CONVERSIONS_HREF}/{conv_id}"


@dataclass(frozen=True, slots=True)
class PageCursor:
    """The position after the last conversion of a page: its ``created_at`` and id."""

    created_at: int
    id: str

    def encode(self) -> str:
        """The opaque ``start`` token: URL-safe base64 of ``<created_at>:<id>``, no padding."""
        raw = f"{self.created_at}:{self.id}".encode()
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @classmethod
    def decode(cls, token: str) -> Self:
        """The cursor in a ``start`` token.

        Raises:
            InvalidPageTokenHttpError: The token is not one `encode` made.
        """
        try:
            raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
            created_at, conv_id = raw.split(":", 1)
        except ValueError:  # binascii.Error and UnicodeError included
            raise InvalidPageTokenHttpError from None
        if not (created_at.isascii() and created_at.isdigit()) or not conv_id:
            raise InvalidPageTokenHttpError
        return cls(created_at=int(created_at), id=conv_id)


def conversions_page_href(
    *,
    limit: int,
    statuses: Set[ConversionStatus],
    targets: Set[str],
    start: str | None = None,
) -> str:
    """A page of the list (path and query), with its filters and `limit`; no `start` is the first."""
    params: list[tuple[str, str | list[str]]] = [
        ("limit", str(limit)),
        ("status", sorted(statuses)),
        ("target", sorted(targets)),
    ]
    if start is not None:
        params.append(("start", start))
    return f"{CONVERSIONS_HREF}?{urlencode(params, doseq=True)}"


class ConversionIn(BaseModel):
    """Convert an uploaded file."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "file_id": "3f2b8c1d9e4a4b6f8a7d5c0e1b2a3c4d",
                    "targets": ["webp"],
                    "options": {"quality": 80},
                }
            ]
        },
    )

    file_id: str = Field(min_length=1, description="Id of a file uploaded in this session.")
    targets: list[str] = Field(
        min_length=1, description='Target formats, e.g. ["webp"]. One target for now.'
    )
    options: dict[str, JsonValue] = Field(
        default_factory=dict, description="Converter options, validated before queuing."
    )


class StageOut(StrEnum):
    """Where a conversion is: a stage while it is unfinished, its status once it ended."""

    QUEUED = "queued"
    CONVERTING = "converting"
    PACKAGING = "packaging"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ProgressOut(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"examples": [{"stage": "converting", "step": "encode", "percent": 40}]}
    )

    stage: StageOut = Field(
        description="`queued`, `converting` or `packaging` while unfinished; the final "
        "`succeeded`, `failed` or `cancelled` once it ended."
    )
    step: str | None = Field(
        description='What the converter is doing, e.g. "encode", if known. A `failed` or '
        "`cancelled` conversion keeps the last step it reported."
    )
    percent: int | None = Field(
        description="0-100 once the conversion runs; null while queued. 100 once `succeeded`; "
        "a `failed` or `cancelled` conversion keeps the last percent it reported (null if it "
        "never ran).",
        ge=0,
        le=100,
    )

    @classmethod
    def of(cls, record: ConversionRecord) -> Self:
        if not record.status.finished:
            stage = ProgressStage.QUEUED if record.stage is None else record.stage
            return cls(stage=StageOut(stage), step=record.step, percent=record.percent)
        percent = 100 if record.status is ConversionStatus.SUCCEEDED else record.percent
        return cls(stage=StageOut(record.status), step=record.step, percent=percent)


class QueueOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"name": "fast", "position": 1}]})

    name: str = Field(description='Queue the conversion runs on, e.g. "fast".')
    position: int | None = Field(
        description="Place in the queue (1 starts next) while waiting; null once started, "
        "and until the scheduler has placed it.",
        ge=1,
    )


class SourceOut(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"file_id": "3f2b8c1d9e4a4b6f8a7d5c0e1b2a3c4d", "format": "png"}]
        }
    )

    file_id: str
    format: str


class ResultOut(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "file_id": "b7e1a9c2d4f64e0a9c3b5d7f1a2e4c6b",
                    "href": "/api/v1/files/b7e1a9c2d4f64e0a9c3b5d7f1a2e4c6b",
                }
            ]
        }
    )

    file_id: str
    href: str = Field(description="The result file; download from `{href}/content`.")


def result_out(result_file: str | None) -> ResultOut | None:
    return (
        None if result_file is None else ResultOut(file_id=result_file, href=file_href(result_file))
    )


def errors_out(errors: list[StoredError]) -> list[ErrorOut]:
    return [error_out(core_error_code(e["code"]), e["message"]) for e in errors]


def _maybe(ms: int | None) -> datetime | None:
    return None if ms is None else from_ms(ms)


CONVERSION_EXAMPLE: Final[dict[str, JsonValue]] = {
    "id": "c0ffee00d1ce4a5b8f6e7d8c9b0a1f2e",
    "href": "/api/v1/conversions/c0ffee00d1ce4a5b8f6e7d8c9b0a1f2e",
    "status": "in_progress",
    "attempts": 1,
    "cancel_requested": False,
    "progress": {"stage": "converting", "step": "encode", "percent": 40},
    "queue": {"name": "fast", "position": None},
    "source": {"file_id": "3f2b8c1d9e4a4b6f8a7d5c0e1b2a3c4d", "format": "png"},
    "target": "webp",
    "converter": "image",
    "options": {"quality": 80},
    "result": None,
    "errors": [],
    "created_at": "2026-12-10T10:00:00Z",
    "started_at": "2026-12-10T10:00:01Z",
    "finished_at": None,
    "expires_at": "2026-12-11T10:00:00Z",
    "trace": "8f14e45f-ceea-467f-a8c5-5c5e7b5a1e9d",
}


class ConversionOut(BaseModel):
    """A conversion and where it is."""

    model_config = ConfigDict(json_schema_extra={"examples": [CONVERSION_EXAMPLE]})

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
    progress: ProgressOut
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
    expires_at: datetime = Field(
        description="When it is deleted with its result: until it finishes, the time set at "
        "submit; once finished, `FILE_TTL_SECONDS` after `finished_at`."
    )
    trace: str | None = Field(
        description="The request id (`X-Request-ID`) of the submit, to follow it through the "
        "logs; null for conversions stored before it was recorded."
    )

    @classmethod
    def of(cls, record: ConversionRecord) -> Self:
        return cls(
            id=record.id,
            href=conversion_href(record.id),
            status=record.status,
            attempts=record.attempts,
            cancel_requested=record.cancel,
            progress=ProgressOut.of(record),
            queue=QueueOut(name=record.queue, position=record.queue_position),
            source=SourceOut(file_id=record.source_file, format=record.source_format),
            target=record.target,
            converter=record.converter,
            options=record.options,
            result=result_out(record.result_file),
            errors=errors_out(record.errors),
            created_at=from_ms(record.created_at),
            started_at=_maybe(record.started_at),
            finished_at=_maybe(record.finished_at),
            expires_at=from_ms(record.expires_at),
            trace=record.request_id,
        )


class ConversionListOut(BaseModel):
    """One page of this session's conversions."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "items": [CONVERSION_EXAMPLE],
                    "limit": 20,
                    "first": "/api/v1/conversions?limit=20&status=failed",
                    "next": "/api/v1/conversions?limit=20&status=failed&start=MTc5NjkwMDAwMDAwMDpjMQ",
                }
            ]
        }
    )

    items: list[ConversionOut] = Field(
        description="This session's conversions that match the filters, newest first."
    )
    limit: int = Field(description="The most items a page holds.", ge=1, le=100)
    first: str = Field(description="The first page, with the same filters and `limit`.")
    next: str | None = Field(
        description="The page after this one, with the same filters and `limit`; null on the last."
    )
