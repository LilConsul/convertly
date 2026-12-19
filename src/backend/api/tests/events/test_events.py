"""The SSE endpoints, end to end on fake Redis: the app's real stream reader follows the streams the
conversion functions write, and the tests read the event stream through the TestClient.
"""

import asyncio
import functools
import json
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import routing

from convertly_api import main
from convertly_api.events.reader import StreamReader
from convertly_api.main import app
from convertly_core.infra import keys
from convertly_core.infra.functions.conversions import (
    FINISH,
    PROGRESS,
    START,
    SUCCEED,
    finish_args,
    progress_args,
    start_args,
    succeed_args,
)
from convertly_core.infra.functions.loader import Function, call
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    FileRecord,
    ProgressStage,
    StoredError,
    now_ms,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    import httpx

PING_SECONDS = 0.2
MAX_PINGS = 25  # an idle stream this long (5 s) means the awaited event never came

# A parsed SSE event: its fields, with `data` decoded from JSON.
type Event = dict[str, Any]


@pytest.fixture(autouse=True)
def fast_stream(monkeypatch):
    """A reader that wakes up quickly, and pings often, so a missing event fails fast."""
    monkeypatch.setattr(main, "StreamReader", functools.partial(StreamReader, block_ms=50))
    monkeypatch.setattr(routing, "_PING_INTERVAL", PING_SECONDS)


def run(coro):
    return asyncio.run(coro)


class Events:
    """The events of an SSE response, read one at a time: dicts of ``event``, ``id``, ``data``..."""

    def __init__(self, response: httpx.Response) -> None:
        self._lines: Iterator[str] = response.iter_lines()

    def next(self) -> Event | None:
        """The next event; None once the server ended the stream."""
        event: Event = {}
        pings = 0
        for line in self._lines:
            if line.startswith(":"):
                pings += 1
                assert pings <= MAX_PINGS, "no event arrived"
                continue
            if not line:
                if event:
                    return event
                continue
            name, _, value = line.partition(": ")
            event[name] = json.loads(value) if name == "data" else value
        assert not event, f"stream ended inside an event: {event}"
        return None

    def take(self, count: int) -> list[Event]:
        events = [self.next() for _ in range(count)]
        assert None not in events, f"stream ended early: {events}"
        return [e for e in events if e is not None]


def data(event: Event | None) -> dict[str, Any]:
    assert event is not None
    payload = event["data"]
    assert isinstance(payload, dict)
    return payload


@pytest.fixture
def upload(client, make_png):
    def factory(headers=None):
        files = {"file": ("cat.png", make_png())}
        return client.post("/api/v1/files", files=files, headers=headers).json()["id"]

    return factory


@pytest.fixture
def submit(client, upload):
    """Queue a conversion of a new upload; ``submit(headers=...)`` for another session."""

    def factory(headers=None, target="jpg"):
        body = {"file_id": upload(headers=headers), "targets": [target], "options": {}}
        response = client.post("/api/v1/conversions", json=body, headers=headers)
        assert response.status_code == 202
        return response.json()["id"]

    return factory


@pytest.fixture
def other_session(client) -> dict[str, str]:
    token = client.post("/api/v1/sessions").json()["token"]
    return {"Authorization": f"Bearer {token}"}


def _record(redis, conv_id: str) -> ConversionRecord:
    return ConversionRecord.from_hash(conv_id, run(redis.hgetall(keys.conv(conv_id))))


def _eval(redis, function: Function[..., Any], args: tuple[list[str], list[str]]) -> object:
    script_keys, argv = args
    return run(call(redis, function, script_keys, argv))


def start(redis, conv_id: str) -> None:
    conv = _record(redis, conv_id)
    assert _eval(redis, START, start_args(conv, attempt=1, worker="w1", now=now_ms())) == 1


def progress(redis, conv_id: str, percent: int, step: str | None = None) -> None:
    conv = _record(redis, conv_id)
    args = progress_args(
        conv, worker="w1", stage=ProgressStage.CONVERTING, step=step, percent=percent
    )
    assert _eval(redis, PROGRESS, args) == 1


def fail(redis, conv_id: str) -> None:
    conv = _record(redis, conv_id)
    errors: list[StoredError] = [{"code": "invalid_input", "message": "Not an image."}]
    args = finish_args(conv, ConversionStatus.FAILED, worker="w1", errors=errors, now=now_ms())
    assert _eval(redis, FINISH, args) == 1


def succeed(redis, conv_id: str) -> None:
    start(redis, conv_id)
    conv = _record(redis, conv_id)
    now = now_ms()
    result = FileRecord(
        id=f"r-{conv_id}",
        owner=conv.owner,
        name="cat.jpg",
        size=3,
        format="jpg",
        sha256="c" * 64,
        created_at=now,
        expires_at=conv.expires_at,
        kind="result",
    )
    assert _eval(redis, SUCCEED, succeed_args(conv, result, worker="w1", now=now, report=None)) == 1


def conversion_url(conv_id: str) -> str:
    return f"/api/v1/conversions/{conv_id}/events"


def test_conversion_stream_snapshot_progress_done(client, submit, redis):
    conv_id = submit()
    [(queued_id, _)] = run(redis.xrevrange(keys.conv_events(conv_id), count=1))

    with client.stream("GET", conversion_url(conv_id)) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = Events(response)
        snapshot = events.next()
        start(redis, conv_id)
        progress(redis, conv_id, 40, step="frame 2 of 5")
        converting, forty = events.take(2)
        fail(redis, conv_id)
        done = events.next()
        end = events.next()

    assert snapshot is not None
    assert snapshot["event"] == "snapshot"
    assert snapshot["retry"] == "3000"
    assert snapshot["id"] == queued_id
    [item] = data(snapshot)["items"]
    assert item["id"] == conv_id
    assert item["status"] == "not_started"
    assert converting["event"] == "progress"
    assert data(converting) == {
        "conversion_id": conv_id,
        "stage": "converting",
        "step": None,
        "percent": 0,
        "queue_position": None,
        "estimated_start": None,
        "batch_id": None,
    }
    assert data(forty)["percent"] == 40
    assert data(forty)["step"] == "frame 2 of 5"
    assert done is not None
    assert done["event"] == "done"
    assert done["id"]
    assert data(done)["status"] == "failed"
    assert data(done)["errors"][0]["code"] == "invalid_input"
    assert end is None


def test_late_client_gets_done_without_stream_entry(client, submit, redis):
    conv_id = submit()
    succeed(redis, conv_id)
    run(redis.delete(keys.conv_events(conv_id)))

    with client.stream("GET", conversion_url(conv_id)) as response:
        events = Events(response)
        snapshot, done = events.take(2)
        end = events.next()

    assert snapshot["event"] == "snapshot"
    assert data(snapshot)["items"][0]["status"] == "succeeded"
    assert done["event"] == "done"
    assert data(done) == {
        "conversion_id": conv_id,
        "status": "succeeded",
        "result": {"file_id": f"r-{conv_id}", "href": f"/api/v1/files/r-{conv_id}"},
        "errors": [],
        "batch_id": None,
    }
    assert end is None


def test_resume_with_last_event_id_has_no_gap_or_duplicate(client, submit, redis):
    conv_id = submit()
    with client.stream("GET", conversion_url(conv_id)) as response:
        events = Events(response)
        events.next()  # the snapshot
        start(redis, conv_id)
        progress(redis, conv_id, 20)
        _, second = events.take(2)
    progress(redis, conv_id, 60)  # while the client is away

    headers = {"Last-Event-ID": str(second["id"])}
    with client.stream("GET", conversion_url(conv_id), headers=headers) as response:
        events = Events(response)
        third = events.next()
        progress(redis, conv_id, 80)
        fourth = events.next()
        fail(redis, conv_id)
        done = events.next()
        end = events.next()

    assert data(second)["percent"] == 20
    assert third is not None
    assert third["event"] == "progress"
    assert data(third)["percent"] == 60
    assert data(fourth)["percent"] == 80
    assert done is not None
    assert done["event"] == "done"
    assert end is None


@pytest.mark.parametrize("last_event_id", ["garbage", "1-0", "99999999999999-0"])
def test_unknown_last_event_id_gets_snapshot(client, submit, redis, last_event_id):
    conv_id = submit()
    headers = {"Last-Event-ID": last_event_id}

    with client.stream("GET", conversion_url(conv_id), headers=headers) as response:
        assert response.status_code == 200
        events = Events(response)
        first = events.next()
        start(redis, conv_id)
        live = events.next()

    assert first is not None
    assert first["event"] == "snapshot"
    assert data(first)["items"][0]["id"] == conv_id
    assert data(live)["stage"] == "converting"


def test_reconnect_after_done_gets_done_again(client, submit, redis):
    conv_id = submit()
    start(redis, conv_id)
    fail(redis, conv_id)
    done_id = run(redis.xrevrange(keys.conv_events(conv_id), count=1))[0][0]

    headers = {"Last-Event-ID": done_id}
    with client.stream("GET", conversion_url(conv_id), headers=headers) as response:
        events = Events(response)
        done = events.next()
        end = events.next()

    assert done is not None
    assert done["event"] == "done"
    assert data(done)["status"] == "failed"
    assert end is None


def test_other_sessions_conversion_is_404(client, submit, other_session):
    conv_id = submit()

    response = client.get(conversion_url(conv_id), headers=other_session)

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "not_found"


def test_unknown_conversion_is_404(client):
    response = client.get(conversion_url("nope"))

    assert response.status_code == 404


def test_session_stream_carries_every_conversion(client, submit, redis, other_session):
    first, second = submit(), submit(target="gif")
    theirs = submit(headers=other_session)

    with client.stream("GET", "/api/v1/events") as response:
        assert response.status_code == 200
        events = Events(response)
        snapshot = events.next()
        start(redis, theirs)
        start(redis, first)
        start(redis, second)
        live = events.take(2)

    assert snapshot is not None
    assert snapshot["event"] == "snapshot"
    assert snapshot["retry"] == "3000"
    assert [item["id"] for item in data(snapshot)["items"]] == [second, first]
    assert [data(e)["conversion_id"] for e in live] == [first, second]
    assert all(e["event"] == "progress" for e in live)


def test_session_snapshot_lists_recent_finished_conversions(client, submit, redis):
    finished, queued = submit(), submit(target="gif")
    succeed(redis, finished)

    with client.stream("GET", "/api/v1/events") as response:
        snapshot = Events(response).next()

    items = {item["id"]: item for item in data(snapshot)["items"]}
    assert items[finished]["status"] == "succeeded"
    assert items[finished]["result"]["href"] == f"/api/v1/files/r-{finished}"
    assert items[queued]["status"] == "not_started"


def test_session_stream_resumes_by_last_event_id(client, submit, redis):
    conv_id = submit()
    queued_id = run(redis.xrevrange(keys.session_events(_record(redis, conv_id).owner), count=1))
    start(redis, conv_id)

    headers = {"Last-Event-ID": queued_id[0][0]}
    with client.stream("GET", "/api/v1/events", headers=headers) as response:
        first = Events(response).next()

    assert first is not None
    assert first["event"] == "progress"
    assert data(first)["stage"] == "converting"


def test_session_stream_without_a_session_starts_one(client):
    client.cookies.clear()

    with client.stream("GET", "/api/v1/events") as response:
        assert response.status_code == 200
        assert "convertly_session=" in response.headers["set-cookie"]
        snapshot = Events(response).next()

    assert data(snapshot) == {"items": []}


def test_disconnect_closes_the_subscription(client, submit, redis):
    conv_id = submit()
    owner = _record(redis, conv_id).owner
    reader = app.state.reader

    with client.stream("GET", "/api/v1/events") as response:
        events = Events(response)  # kept: dropping the line iterator closes the response
        events.next()
        assert keys.session_events(owner) in reader.followed
    with client.stream("GET", conversion_url(conv_id)) as response:
        events = Events(response)
        events.next()
        assert keys.conv_events(conv_id) in reader.followed

    assert reader.followed == set()


def test_second_client_joins_a_key_the_reader_already_follows(client, submit, redis):
    conv_id = submit()

    with client.stream("GET", conversion_url(conv_id)) as first_response:
        first = Events(first_response)
        first.next()  # the snapshot
        start(redis, conv_id)
        progress(redis, conv_id, 20)
        first.take(2)  # the reader's cursor is now ahead of the snapshot
        with client.stream("GET", conversion_url(conv_id)) as second_response:
            second = Events(second_response)
            snapshot = second.next()
            progress(redis, conv_id, 40)
            progress(redis, conv_id, 60)
            live = second.take(2)
            first_live = first.take(2)

    assert snapshot is not None
    assert snapshot["event"] == "snapshot"
    assert [data(e)["percent"] for e in live] == [40, 60]
    assert [data(e)["percent"] for e in first_live] == [40, 60]


def test_malformed_entries_are_skipped(client, submit, redis):
    conv_id = submit()
    stream = keys.conv_events(conv_id)
    before = run(redis.xrevrange(stream, count=1))[0][0]
    run(redis.xadd(stream, {"event": "nonsense"}))  # replayed
    start(redis, conv_id)

    headers = {"Last-Event-ID": before}
    with client.stream("GET", conversion_url(conv_id), headers=headers) as response:
        events = Events(response)
        replayed = events.next()
        run(redis.xadd(stream, {"event": "progress"}))  # live, no conversion_id
        progress(redis, conv_id, 50)
        live = events.next()

    assert data(replayed)["stage"] == "converting"
    assert data(live)["percent"] == 50


def test_openapi_documents_the_event_models(client):
    schema = client.get("/api/openapi.json").json()

    assert "/api/v1/events" in schema["paths"]
    assert "/api/v1/conversions/{conversion_id}/events" in schema["paths"]
    for name in ("SnapshotOut", "ProgressEventOut", "DoneEventOut"):
        assert name in schema["components"]["schemas"]
    ok = schema["paths"]["/api/v1/events"]["get"]["responses"]["200"]
    assert "text/event-stream" in ok["content"]
    assert ok["content"]["text/event-stream"]["schema"] == {"$ref": "#/components/schemas/EventOut"}
    assert "browser" in schema["components"]["schemas"]["EventOut"]["description"]


SUMMARY = {
    "total": 1,
    "held": 0,
    "queued": 0,
    "running": 1,
    "succeeded": 0,
    "failed": 0,
    "cancelled": 0,
    "skipped": 0,
    "percent": 40,
}


@pytest.fixture
def batch(client, upload):
    """Submit a batch of one new upload; its BatchOut body."""
    body = {"file_ids": [upload()], "targets": ["jpg"]}
    response = client.post("/api/v1/batches", json=body)
    assert response.status_code == 202
    return response.json()


def batch_entry(redis, batch_id: str, owner: str, **fields: str) -> None:
    """Append an entry the scheduler's batches job writes, to the batch's and the session's stream."""
    for stream in (keys.batch_events(batch_id), keys.session_events(owner)):
        run(redis.xadd(stream, {"batch_id": batch_id, **fields}))


def owner_of(redis, batch_id: str) -> str:
    return str(run(redis.hget(keys.batch(batch_id), "owner")))


def test_batch_stream_snapshot_batch_then_done(client, batch, redis):
    batch_id = batch["id"]
    owner = owner_of(redis, batch_id)
    with client.stream("GET", f"/api/v1/batches/{batch_id}/events") as response:
        assert response.status_code == 200
        events = Events(response)
        snapshot = events.next()
        batch_entry(
            redis, batch_id, owner, event="batch", status="in_progress", summary=json.dumps(SUMMARY)
        )
        progress_event = events.next()
        run(redis.hset(keys.batch(batch_id), "status", "failed"))
        batch_entry(redis, batch_id, owner, event="done", status="failed")
        done = events.next()
        end = events.next()

    assert snapshot is not None
    assert snapshot["event"] == "snapshot"
    assert data(snapshot)["batch_id"] == batch_id
    assert data(snapshot)["counts"]["total"] == 1
    assert progress_event is not None
    assert progress_event["event"] == "batch"
    assert data(progress_event) == {
        "batch_id": batch_id,
        "status": "in_progress",
        "counts": {field: count for field, count in SUMMARY.items() if field != "percent"},
        "percent": 40,
    }
    assert done is not None
    assert done["event"] == "done"
    assert data(done) == {"batch_id": batch_id, "status": "failed"}
    assert end is None


def test_finished_batch_gets_done_at_once(client, batch, redis):
    run(redis.hset(keys.batch(batch["id"]), "status", "succeeded"))
    with client.stream("GET", f"/api/v1/batches/{batch['id']}/events") as response:
        events = Events(response)
        snapshot, done = events.take(2)
        end = events.next()
    assert snapshot["event"] == "snapshot"
    assert done["event"] == "done"
    assert data(done) == {"batch_id": batch["id"], "status": "succeeded"}
    assert end is None


def test_another_sessions_batch_stream_is_404(client, batch, other_session):
    response = client.get(f"/api/v1/batches/{batch['id']}/events", headers=other_session)
    assert response.status_code == 404


def test_session_stream_carries_batch_and_batch_done(client, batch, redis):
    batch_id = batch["id"]
    owner = owner_of(redis, batch_id)
    with client.stream("GET", "/api/v1/events") as response:
        events = Events(response)
        events.next()  # snapshot
        batch_entry(
            redis, batch_id, owner, event="batch", status="in_progress", summary=json.dumps(SUMMARY)
        )
        batch_entry(redis, batch_id, owner, event="batch_done", status="succeeded")
        summary, finished = events.take(2)
    assert summary["event"] == "batch"
    assert data(summary)["percent"] == 40
    assert finished["event"] == "batch_done"
    assert data(finished) == {"batch_id": batch_id, "status": "succeeded"}


def test_item_events_carry_the_batch_id(client, batch, redis):
    [item] = batch["items"]["items"]
    with client.stream("GET", conversion_url(item["id"])) as response:
        events = Events(response)
        events.next()  # snapshot
        start(redis, item["id"])
        converting = events.next()
    assert data(converting)["batch_id"] == batch["id"]
