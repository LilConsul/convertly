"""Running conversions: `convert()` for one file, and `Job` / `run_job()` for the queue.

Batches (`plan_batch`, the plan types and the batch events) are re-exported here, never from
`convertly_core` itself, which stays stdlib-only for the completion fast path.
"""

from convertly_core.engine.batch import (
    BatchInput,
    BatchItem,
    BatchPlan,
    ExistingPolicy,
    Failed,
    Skipped,
    plan_batch,
)
from convertly_core.engine.batch_events import (
    BATCH_EVENT,
    BatchEvent,
    BatchFinished,
    BatchListener,
    ItemFinished,
    ItemProgress,
    ItemStarted,
    Tally,
    guarded_listener,
    planned_events,
)

__all__ = [
    "BATCH_EVENT",
    "BatchEvent",
    "BatchFinished",
    "BatchInput",
    "BatchItem",
    "BatchListener",
    "BatchPlan",
    "ExistingPolicy",
    "Failed",
    "ItemFinished",
    "ItemProgress",
    "ItemStarted",
    "Skipped",
    "Tally",
    "guarded_listener",
    "plan_batch",
    "planned_events",
]
