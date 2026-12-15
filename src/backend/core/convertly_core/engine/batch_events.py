"""Batch events: what a batch tells its listeners while it runs, and how they are counted.

Whoever runs a batch emits these events, whoever shows it listens. They are Pydantic models
because they cross a process boundary (pool to main process) and, later, a network one.
A listener is advisory: one that raises is logged and never fails the batch.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, Field, TypeAdapter

from convertly_core.engine.batch import Skipped
from convertly_core.framework.models import Report

if TYPE_CHECKING:
    from convertly_core.engine.batch import BatchPlan

logger = logging.getLogger(__name__)


class ItemStarted(BaseModel):
    """An item began converting; `index` is its position in `BatchPlan.items`."""

    type: Literal["item_started"] = "item_started"
    index: int
    src: Path


class ItemProgress(BaseModel):
    """The item's own `Progress`, passed through."""

    type: Literal["item_progress"] = "item_progress"
    index: int
    fraction: float
    stage: str


class ItemFinished(BaseModel):
    """An item is done; `code` and `message` are the skip or error code and text."""

    type: Literal["item_finished"] = "item_finished"
    index: int
    status: Literal["converted", "skipped", "failed", "not_started"]
    output: Path | None
    code: str | None
    message: str | None
    input_size: int | None
    output_size: int | None
    seconds: float | None
    trashed: bool = False  # --replace: the original was moved to the system trash
    report: Report | None = None  # what the converter reported, from its `ConversionResult`


class BatchFinished(BaseModel):
    """The last event of every batch, also after `--fail-fast` and Ctrl+C."""

    type: Literal["batch_finished"] = "batch_finished"
    converted: int
    skipped: int
    failed: int
    not_started: int
    interrupted: bool


type BatchEvent = Annotated[
    ItemStarted | ItemProgress | ItemFinished | BatchFinished, Field(discriminator="type")
]
type BatchListener = Callable[[BatchEvent], None]

BATCH_EVENT: TypeAdapter[BatchEvent] = TypeAdapter(BatchEvent)


def planned_events(plan: BatchPlan) -> list[ItemFinished]:
    """The `ItemFinished` events of items skipped or failed at planning, in item order."""
    events: list[ItemFinished] = []
    for index, item in enumerate(plan.items):
        if item.outcome is None:
            continue
        events.append(
            ItemFinished(
                index=index,
                status="skipped" if isinstance(item.outcome, Skipped) else "failed",
                output=None,
                code=item.outcome.code,
                message=item.outcome.message,
                input_size=item.input_size,
                output_size=None,
                seconds=None,
            )
        )
    return events


@dataclass(slots=True)
class Tally:
    """Counts finished items, so the CLI summary and a future API record agree."""

    converted: int = 0
    skipped: int = 0
    failed: int = 0
    not_started: int = 0

    def add(self, event: BatchEvent) -> None:
        """Count `event` if it is an `ItemFinished`; ignore every other event."""
        if isinstance(event, ItemFinished):
            setattr(self, event.status, getattr(self, event.status) + 1)

    def finished(self, *, interrupted: bool) -> BatchFinished:
        """The closing event with the counts so far."""
        return BatchFinished(
            converted=self.converted,
            skipped=self.skipped,
            failed=self.failed,
            not_started=self.not_started,
            interrupted=interrupted,
        )


def guarded_listener(listener: BatchListener) -> BatchListener:
    """Wrap `listener` so an error in it is logged instead of failing the batch."""

    def notify(event: BatchEvent) -> None:
        try:
            listener(event)
        except Exception:  # the caller's code: a listener must never fail a batch
            logger.warning(f"Batch listener failed on {event.type!r}", exc_info=True)

    return notify
