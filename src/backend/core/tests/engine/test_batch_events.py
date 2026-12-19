import logging
from pathlib import Path

import pytest

from convertly_core.engine.batch import BatchItem, BatchPlan, Failed, Skipped
from convertly_core.engine.batch_events import (
    BATCH_EVENT,
    BatchEvent,
    BatchFinished,
    ItemFinished,
    ItemProgress,
    ItemStarted,
    Tally,
    guarded_listener,
    planned_events,
)
from convertly_core.errors import SkipCode
from convertly_core.framework.models import WebpReport


def item(name: str, outcome: Skipped | Failed | None, size: int | None = 10) -> BatchItem:
    return BatchItem(
        src=Path(name),
        source_format=None,
        input_size=size,
        converter=None,
        options={},
        dropped=(),
        output=None,
        replace=False,
        renamed_from=None,
        outcome=outcome,
    )


def finished(status: str) -> ItemFinished:
    return ItemFinished(
        index=0,
        status=status,  # ty: ignore[invalid-argument-type]
        output=None,
        code=None,
        message=None,
        input_size=None,
        output_size=None,
        seconds=None,
    )


@pytest.mark.parametrize(
    "event",
    [
        ItemStarted(index=1, src=Path("a.png")),
        ItemProgress(index=1, fraction=0.5, stage="encode"),
        ItemFinished(
            index=1,
            status="converted",
            output=Path("a.webp"),
            code=None,
            message=None,
            input_size=10,
            output_size=5,
            seconds=0.2,
        ),
        BatchFinished(converted=1, skipped=2, failed=3, not_started=4, interrupted=True),
    ],
)
def test_event_json_round_trip(event: BatchEvent):
    assert BATCH_EVENT.validate_json(event.model_dump_json()) == event


def test_planned_events_come_first_and_once():
    plan = BatchPlan(
        "webp",
        (
            item("a.png", None),
            item("b.pdf", Skipped(SkipCode.UNSUPPORTED, "pdf -> webp is not supported")),
            item("c.png", Failed("invalid_input", "broken", ()), size=None),
        ),
    )

    events = planned_events(plan)

    assert [(e.index, e.status, e.code, e.message, e.input_size) for e in events] == [
        (1, "skipped", "unsupported", "pdf -> webp is not supported", 10),
        (2, "failed", "invalid_input", "broken", None),
    ]
    assert all(e.output is None and e.output_size is None and e.seconds is None for e in events)


def test_tally_counts_finished_only():
    tally = Tally()
    for event in (
        ItemStarted(index=0, src=Path("a")),
        ItemProgress(index=0, fraction=0.1, stage="x"),
        finished("converted"),
        finished("converted"),
        finished("skipped"),
        finished("failed"),
        finished("not_started"),
    ):
        tally.add(event)

    assert tally.finished(interrupted=True) == BatchFinished(
        converted=2, skipped=1, failed=1, not_started=1, interrupted=True
    )
    assert Tally().finished(interrupted=False) == BatchFinished(
        converted=0, skipped=0, failed=0, not_started=0, interrupted=False
    )


def test_guarded_listener_swallows(caplog):
    seen: list[BatchEvent] = []

    def listener(event: BatchEvent) -> None:
        seen.append(event)
        raise RuntimeError("boom")

    event = ItemStarted(index=0, src=Path("a"))
    with caplog.at_level(logging.WARNING):
        guarded_listener(listener)(event)

    assert seen == [event]
    assert "item_started" in caplog.text


def test_item_finished_trashed_defaults_false():
    event = ItemFinished(
        index=0,
        status="converted",
        output=Path("a.jpg"),
        code=None,
        message=None,
        input_size=1,
        output_size=1,
        seconds=0.1,
    )
    assert event.trashed is False
    assert event.model_dump(mode="json")["trashed"] is False


def test_batch_item_carries_report():
    report = WebpReport(original_size=10, new_size=5, mode="lossless", ssim=1.0)
    event = ItemFinished(
        index=0,
        status="converted",
        output=Path("a.webp"),
        code=None,
        message=None,
        input_size=10,
        output_size=5,
        seconds=0.1,
        report=report,
    )
    assert event.report == report
    assert BATCH_EVENT.validate_json(event.model_dump_json()) == event
    assert finished("converted").report is None
