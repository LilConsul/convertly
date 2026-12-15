"""A batch's counts and final status, computed from its items (never stored as counters).

The API (status reads) and the scheduler (summary events, the final status) both use these, so
the two never disagree. Pure data: no Redis import.
"""

from typing import TYPE_CHECKING

from convertly_core.infra.records import (
    BatchStatus,
    BatchSummary,
    ConversionStatus,
    ProgressStage,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from convertly_core.infra.records import ConversionRecord


def _percent(item: ConversionRecord | None) -> int:
    if item is None or item.status.finished:
        return 100
    return item.percent or 0


def summarize(items: Sequence[ConversionRecord | None], *, skipped: int = 0) -> BatchSummary:
    """The counts and combined percent of a batch's items, in any order.

    A gone item (None: its hash expired) counts as failed. `skipped` pairs (planned but not
    converted: `same_format`, `unsupported`, as `plan_pairs` and the CLI skip them) count as
    done. A finished item counts 100 towards the percent, a held or queued one 0, a running one
    its last reported percent.
    """
    counts = dict.fromkeys(("held", "queued", "running", "succeeded", "failed", "cancelled"), 0)
    for item in items:
        counts[_bucket(item)] += 1
    total = len(items) + skipped
    done = sum(_percent(item) for item in items) + 100 * skipped
    percent = round(done / total) if total else 0
    return BatchSummary(total=total, skipped=skipped, percent=percent, **counts)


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
