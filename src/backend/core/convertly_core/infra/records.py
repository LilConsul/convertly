"""The records the API and the worker keep in Redis hashes, and how they are encoded.

Both services read and write the same hashes (``file:{id}``, ``conv:{id}``; see
``docs/info/redis-keys.md``), so the field encoding lives here, next to the key names in
`convertly_core.infra.keys`. Times are Unix epoch milliseconds (UTC). Pure data: no Redis import.
"""

import hashlib
import json
import time
from enum import StrEnum
from typing import TYPE_CHECKING, Literal, Self, TypedDict

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationError,
    field_serializer,
    field_validator,
)

from convertly_core.errors import BatchErrorCode, SkipCode, UnpackErrorCode  # noqa: TC001 - Pydantic reads the TypedDicts at runtime
from convertly_core.framework.models import Report

if TYPE_CHECKING:
    from collections.abc import Mapping


def now_ms() -> int:
    """The current time as Unix epoch milliseconds."""
    return time.time_ns() // 1_000_000


def reuse_key(
    *, sha256: str, target: str, options: Mapping[str, JsonValue], converter: str, version: str
) -> str:
    """Names the result of converting this content to `target` with these options.

    The SHA-256 hex of the canonical JSON (sorted keys) of the five parts, so the same content,
    target, options, converter and converter version always give the same key.
    """
    canonical = json.dumps(
        {
            "sha256": sha256,
            "target": target,
            "options": options,
            "converter": converter,
            "version": version,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


class RecordError(ValueError):
    """A Redis hash that does not hold a valid record (missing or malformed fields)."""


class ConversionStatus(StrEnum):
    """Where a conversion is. Moves forward only: never back from a finished status."""

    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def finished(self) -> bool:
        """True for the final statuses."""
        return self in {
            ConversionStatus.SUCCEEDED,
            ConversionStatus.FAILED,
            ConversionStatus.CANCELLED,
        }


class ProgressStage(StrEnum):
    """Where a conversion is before it finishes (``done`` is the status, not a stage)."""

    QUEUED = "queued"
    CONVERTING = "converting"
    PACKAGING = "packaging"
    # A batch item created but not released to the queue yet (the batch is over its free slots).
    HELD = "held"


class StoredError(TypedDict):
    """Why a conversion failed: a stable error code and a message for developers."""

    code: str
    message: str


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    id: str

    def to_hash(self) -> dict[str, str]:
        """The fields to ``HSET``: strings as they are, everything else as JSON; no `id`."""
        dumped = self.model_dump(mode="json", exclude_none=True, exclude={"id"})
        return {k: v if isinstance(v, str) else json.dumps(v) for k, v in dumped.items()}

    @classmethod
    def from_hash(cls, record_id: str, fields: Mapping[str, str]) -> Self:
        """Decode an ``HGETALL`` result.

        Raises:
            RecordError: Fields are missing or malformed.
        """
        try:
            return cls.model_validate({**fields, "id": record_id})
        except ValidationError as exc:
            raise RecordError(f"{cls.__name__} {record_id} is malformed") from exc


class FileRecord(_Record):
    """``file:{id}``: an upload or a conversion result. The bytes are the blob `sha256`."""

    owner: str
    name: str
    size: int
    format: str
    sha256: str
    created_at: int
    expires_at: int
    kind: Literal["upload", "result"]
    # The batch whose zip this upload was extracted from, if any.
    batch: str | None = None

    def expired(self, *, now: int) -> bool:
        """Whether the file is past its `expires_at` at `now` (epoch ms)."""
        return now >= self.expires_at


class ConversionRecord(_Record):
    """``conv:{id}``: one conversion of a source file to a target format."""

    owner: str
    source_file: str
    source_format: str
    target: str
    converter: str
    options: dict[str, JsonValue] = {}
    status: ConversionStatus
    queue: str
    created_at: int
    expires_at: int
    stage: ProgressStage | None = None
    step: str | None = None
    percent: int | None = None
    result_file: str | None = None
    errors: list[StoredError] = []
    request_id: str | None = None
    started_at: int | None = None
    finished_at: int | None = None
    # Starts so far; a job runs only as attempt `attempts + 1`.
    attempts: int = 0
    # The worker running the current attempt; it holds the lease while worker:{id} lives.
    worker: str | None = None
    # Set by a cancel request; stored as 1 / 0 so Lua checks `cancel == '1'`.
    cancel: bool = False
    # Names reuse:{owner}:{reuse_key}, written on success.
    reuse_key: str | None = None
    # Only the worker opens these options, and the terminal transition removes them.
    sealed_secrets: str | None = Field(default=None, repr=False)
    queue_position: int | None = None
    # When it should start (epoch ms), written with `queue_position` by the scheduler; None
    # while unknown (no live worker, no run-time sample yet) or once it started.
    estimated_start: int | None = None
    # What the converter reported about the result (JSON); set by SUCCEED, absent when none.
    report: Report | None = None
    # The batch this conversion is an item of, if any.
    batch: str | None = None
    # When it joined its pending list: its creation, or a batch item's release from `held`
    # (None while held). The queue timeout counts from it.
    queued_at: int | None = None

    @property
    def waiting_since(self) -> int:
        """When it started waiting in its queue: `queued_at`, else `created_at`."""
        return self.created_at if self.queued_at is None else self.queued_at

    @field_serializer("cancel")
    def _encode_cancel(self, value: bool) -> int:  # noqa: FBT001 - pydantic passes it positionally
        return int(value)

    @field_validator("options", "errors", "report", mode="before")
    @classmethod
    def _decode_json(cls, value: object) -> object:
        return json.loads(value) if isinstance(value, str) else value


class BatchStatus(StrEnum):
    """Where a batch is; the final ones come from its items' counts (see `infra.batches`).

    A zip batch is ``unpacking`` until the worker has made its items.
    """

    UNPACKING = "unpacking"
    IN_PROGRESS = "in_progress"
    SUCCEEDED = "succeeded"
    PARTIALLY_SUCCEEDED = "partially_succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def finished(self) -> bool:
        """True for the final statuses."""
        return self not in {BatchStatus.UNPACKING, BatchStatus.IN_PROGRESS}


class BatchSummary(BaseModel):
    """A batch's counts and combined percent, computed from its items, never incremented."""

    model_config = ConfigDict(frozen=True)

    total: int
    held: int
    queued: int
    running: int
    succeeded: int
    failed: int
    cancelled: int
    # Pairs planned but not converted (same format, unsupported); never a failure.
    skipped: int = 0
    percent: int


class SkippedPair(TypedDict):
    """A requested (file, target) pair that is not converted, and why.

    `code` is a `Skipped` code: `same_format` or `unsupported`.
    """

    file_id: str
    target: str
    code: SkipCode
    message: str


class UnpackError(TypedDict):
    """A zip entry that could not become a file of its batch, and why.

    A file taken from the zip whose pair cannot be converted is a batch's `skipped` or `failed`
    pair, as in a file batch.
    """

    entry: str
    code: UnpackErrorCode
    message: str


class BatchError(TypedDict):
    """Why a whole batch failed: a `BatchErrorCode` and a message for developers."""

    code: BatchErrorCode
    message: str


class FailedPair(TypedDict):
    """A requested (file, target) pair that could not start: no live worker has its converter."""

    file_id: str
    target: str
    converter: str


class BatchRecord(_Record):
    """``batch:{id}``: a batch of conversions; its items are in ``batch:{id}:items``."""

    owner: str
    status: BatchStatus
    created_at: int
    finished_at: int | None = None
    expires_at: int | None = None
    # The counts the scheduler last published, so it publishes only changes.
    summary: BatchSummary | None = None
    # Pairs planned but not converted; counted in `summary.skipped`.
    skipped: list[SkippedPair] = []
    # Pairs that could not start (no worker has the converter); counted in `summary.failed`.
    failed: list[FailedPair] = []
    # When an item last left `held`, or a zip batch's items were created (the batch's creation
    # before either); held items fail when nothing was released for `queue_timeout_seconds`.
    released_at: int | None = None
    # When the scheduler last counted the items, and the newest ``session:{owner}:events`` id
    # that count saw ("" for an empty stream): it counts again after a newer event, or once the
    # count is a minute old.
    counted_at: int | None = None
    counted_at_event: str | None = None
    # The uploaded zip this batch unpacks, and what the unpacking worker needs from the request.
    source_archive: str | None = None
    targets: list[str] = []
    options: dict[str, JsonValue] = {}
    sealed_secrets: str | None = Field(default=None, repr=False)
    # Zip entries that could not become items.
    unpack_errors: list[UnpackError] = []
    # Why the whole batch failed, if it did.
    error: BatchError | None = None
    # One past the highest zip entry index taken as a file (not a count: junk, folders and
    # rejected entries leave gaps), so `entry_file_id(id, i)` for `i < extracted` finds every
    # file a cancel must release.
    extracted: int = 0
    # The request that submitted a zip batch, for the unpack job's logs.
    request_id: str | None = None
    # When the scheduler queued the zip batch's unpack task; unset until it did.
    kicked_at: int | None = None
    # How many times a worker unpacking the zip stopped (the scheduler counts them); the batch
    # fails at `job_max_attempts`.
    unpack_attempts: int = 0

    @field_validator(
        "summary",
        "skipped",
        "failed",
        "targets",
        "options",
        "unpack_errors",
        "error",
        mode="before",
    )
    @classmethod
    def _decode_json(cls, value: object) -> object:
        return json.loads(value) if isinstance(value, str) else value
