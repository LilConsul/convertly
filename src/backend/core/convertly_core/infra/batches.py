"""A batch's counts and final status, computed from its items (never stored as counters).

The API (status reads) and the scheduler (summary events, the final status) both use these, so
the two never disagree. Pure data: no Redis import.
"""

from typing import TYPE_CHECKING, Final

from convertly_core.errors import UnpackErrorCode
from convertly_core.infra.records import (
    BatchStatus,
    BatchSummary,
    ConversionStatus,
    ProgressStage,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_core.infra.records import BatchRecord, ConversionRecord


# Codes of zip entries nothing could have converted: they count like skipped pairs.
_UNPACK_SKIPS: Final = frozenset({UnpackErrorCode.SKIPPED, UnpackErrorCode.UNKNOWN_FORMAT})


def _percent(item: ConversionRecord | None) -> int:
    if item is None or item.status.finished:
        return 100
    return item.percent or 0


def summarize(
    items: Sequence[ConversionRecord | None], *, skipped: int = 0, failed: int = 0
) -> BatchSummary:
    """The counts and combined percent of a batch's items, in any order.

    A gone item (None: its hash expired) counts as failed. `skipped` pairs (planned but not
    converted: `same_format`, `unsupported`, as `plan_pairs` and the CLI skip them) count as
    done; `failed` pairs (that could not start: `missing_tool`, a failed item in the CLI) as
    failed. A finished item counts 100 towards the percent, a held or queued one 0, a running
    one its last reported percent.
    """
    counts = dict.fromkeys(("held", "queued", "running", "succeeded", "failed", "cancelled"), 0)
    for item in items:
        counts[_bucket(item)] += 1
    counts["failed"] += failed
    total = len(items) + skipped + failed
    done = sum(_percent(item) for item in items) + 100 * (skipped + failed)
    percent = round(done / total) if total else 0
    return BatchSummary(total=total, skipped=skipped, percent=percent, **counts)


def summarize_batch(batch: BatchRecord, items: Sequence[ConversionRecord | None]) -> BatchSummary:
    """`summarize` for `batch`, counting its skipped and failed pairs and its zip's entries too.

    A zip entry that could not become a file counts once, whatever the targets: as skipped when
    nothing could have converted it (a link, an unknown format: an unsupported pair of a file
    batch is skipped too), else as failed (it did not fit in the storage quota).
    """
    lost = sum(1 for error in batch.unpack_errors if error["code"] not in _UNPACK_SKIPS)
    passed = len(batch.unpack_errors) - lost
    return summarize(items, skipped=len(batch.skipped) + passed, failed=len(batch.failed) + lost)


def _bucket(item: ConversionRecord | None) -> str:
    if item is None:
        return "failed"
    match item.status:
        case ConversionStatus.NOT_STARTED:
            return "held" if item.stage is ProgressStage.HELD else "queued"
        case ConversionStatus.IN_PROGRESS:
            return "running"
        case status:
            return status.value


def final_status(summary: BatchSummary) -> BatchStatus | None:
    """The batch's final status from its counts; None while any item is unfinished."""
    if summary.held + summary.queued + summary.running:
        return None
    if summary.succeeded + summary.skipped == summary.total and summary.succeeded:
        return BatchStatus.SUCCEEDED
    if summary.succeeded:
        return BatchStatus.PARTIALLY_SUCCEEDED
    return BatchStatus.FAILED if summary.failed else BatchStatus.CANCELLED
