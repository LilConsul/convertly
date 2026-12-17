import asyncio
import json

import pytest

from convertly_api.conversions.schemas import StageOut
from convertly_api.events.schemas import (
    BatchDoneEventOut,
    BatchEventOut,
    DoneEventOut,
    ProgressEventOut,
    done_of,
    event_of,
)
from convertly_api.files.schemas import file_href
from convertly_core.infra import keys
from convertly_core.infra.functions import call
from convertly_core.infra.records import (
    BatchStatus,
    ConversionRecord,
    ConversionStatus,
    FileRecord,
    now_ms,
)
from convertly_core.infra.scripts import START, SUCCEED, start_args, succeed_args

RECORD = ConversionRecord(
    id="c1",
    owner="o",
    source_file="f1",
    source_format="png",
    target="jpg",
    converter="image",
    status=ConversionStatus.SUCCEEDED,
    queue="fast",
    created_at=1_000,
    expires_at=2_000,
    result_file="r1",
)


def run(coro):
    return asyncio.run(coro)


def test_event_of_progress():
    event = event_of(
        {
            "event": "progress",
            "conversion_id": "c1",
            "stage": "converting",
            "step": "encode",
            "percent": "42",
        }
    )

    assert event == ProgressEventOut(
        conversion_id="c1",
        stage=StageOut.CONVERTING,
        step="encode",
        percent=42,
        queue_position=None,
        batch_id=None,
    )


def test_event_of_progress_while_queued_carries_the_position():
    event = event_of(
        {"event": "progress", "conversion_id": "c1", "stage": "queued", "queue_position": "3"}
    )

    assert isinstance(event, ProgressEventOut)
    assert event.queue_position == 3
    assert event.percent is None


def test_event_of_done_succeeded():
    event = event_of(
        {"event": "done", "conversion_id": "c1", "status": "succeeded", "result_file": "r1"}
    )

    assert isinstance(event, DoneEventOut)
    assert event.status is ConversionStatus.SUCCEEDED
    assert event.result is not None
    assert event.result.file_id == "r1"
    assert event.result.href == file_href("r1")
    assert event.errors == []


def test_event_of_done_failed_maps_error_codes():
    event = event_of(
        {
            "event": "done",
            "conversion_id": "c1",
            "status": "failed",
            "errors": '[{"code": "invalid_input", "message": "Not an image."}]',
        }
    )

    assert isinstance(event, DoneEventOut)
    assert event.result is None
    [error] = event.errors
    assert error.code == "invalid_input"
    assert error.message == "Not an image."
    assert error.more_info


def test_event_of_done_cancelled_has_no_errors():
    event = event_of(
        {"event": "done", "conversion_id": "c1", "status": "cancelled", "errors": "[]"}
    )

    assert isinstance(event, DoneEventOut)
    assert event.status is ConversionStatus.CANCELLED
    assert event.errors == []


def test_event_of_rejects_unknown_event():
    with pytest.raises(ValueError, match="unknown"):
        event_of({"event": "bogus", "conversion_id": "c1"})


def test_done_of_matches_event_of(client, make_png, redis):
    file_id = client.post("/api/v1/files", files={"file": ("cat.png", make_png())}).json()["id"]
    body = {"file_id": file_id, "targets": ["jpg"], "options": {}}
    conv_id = client.post("/api/v1/conversions", json=body).json()["id"]
    now = now_ms()
    conv = ConversionRecord.from_hash(conv_id, run(redis.hgetall(keys.conv(conv_id))))
    script_keys, argv = start_args(conv, attempt=1, worker="w1", now=now)
    run(call(redis, START, script_keys, argv))
    result = FileRecord(
        id="r1",
        owner=conv.owner,
        name="cat.jpg",
        size=3,
        format="jpg",
        sha256="c" * 64,
        created_at=now,
        expires_at=conv.expires_at,
        kind="result",
    )
    script_keys, argv = succeed_args(conv, result, worker="w1", now=now, report=None)
    assert run(call(redis, SUCCEED, script_keys, argv)) == 1

    entries = run(redis.xrange(keys.conv_events(conv_id)))
    done = [fields for _, fields in entries if fields["event"] == "done"]
    record = ConversionRecord.from_hash(conv_id, run(redis.hgetall(keys.conv(conv_id))))

    assert len(done) == 1
    assert done_of(record) == event_of(done[0])


def test_event_of_batch_entries():
    summary = {
        "total": 2,
        "held": 0,
        "queued": 0,
        "running": 1,
        "succeeded": 1,
        "failed": 0,
        "cancelled": 0,
        "percent": 70,
    }
    batch = event_of(
        {
            "event": "batch",
            "batch_id": "b1",
            "status": "in_progress",
            "summary": json.dumps(summary),
        }
    )
    assert isinstance(batch, BatchEventOut)
    assert (batch.counts.running, batch.percent) == (1, 70)
    for name in ("done", "batch_done"):
        done = event_of({"event": name, "batch_id": "b1", "status": "succeeded"})
        assert done == BatchDoneEventOut(batch_id="b1", status=BatchStatus.SUCCEEDED)


def test_event_of_a_batch_item_carries_its_batch_id():
    event = event_of({"event": "progress", "conversion_id": "c1", "batch_id": "b1"})
    assert isinstance(event, ProgressEventOut)
    assert event.batch_id == "b1"
