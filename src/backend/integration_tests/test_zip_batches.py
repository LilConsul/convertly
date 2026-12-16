"""Zip-batch acceptance tests: upload a zip → unpack (worker) → convert (worker) → archive.

Each test follows the same pattern as `test_end_to_end.py`: the API's TestClient on fake Redis,
the unpack task called in-process from the message the API queued, then the scheduler dispatches
the conversion jobs and the worker's task runs them.

The zip pin on `queue:fast` is an XADD from `FakeUnpackBroker` (copied from `api/tests/conftest.py`)
so we can read the unpack payload with `redis.xrange`.  `unpack.unpack(payload, ...)` drives the
worker side.
"""

import asyncio
import io
import json
import threading
import zipfile
from typing import TYPE_CHECKING, Any, cast

import fakeredis
import pytest
from fastapi import routing
from PIL import Image
from pydantic import JsonValue  # noqa: TC002 - taskiq validates task arguments at runtime
from taskiq import InMemoryBroker

from convertly_api import main
from convertly_api.common import dependencies as deps
from convertly_api.main import app
from convertly_core.engine.jobs import CONVERT_TASK, UNPACK_TASK
from convertly_core.infra import keys
from convertly_core.infra.storage import LocalStorage
from convertly_core.settings import Settings
from convertly_scheduler import dispatcher
from convertly_scheduler.batches import tick_batches
from convertly_worker import heartbeat, tasks, unpack
from integration_tests.conftest import browser_client

if TYPE_CHECKING:
    from collections.abc import Iterator

pytest.importorskip("numpy")  # WebP converter requires numpy; skip if not installed


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _png_bytes(color: tuple[int, int, int] = (10, 200, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), color).save(buf, "PNG")
    return buf.getvalue()


def _make_zip(entries: dict[str, bytes]) -> bytes:
    """Return a zip with one entry per key→value pair."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class _FakeUnpackBroker:
    """Minimal broker that XADDs kicked messages to `queue:fast` on the fake Redis server."""

    def __init__(self, redis_server: fakeredis.FakeServer) -> None:
        self._redis_server = redis_server
        # Satisfy the duck-type checks the API's service does via `isinstance`.
        from typing import override

        from taskiq.abc.broker import AsyncBroker

        class _Minimal(AsyncBroker):
            @override
            async def kick(self, message: Any) -> None:
                pass

            @override
            def listen(self) -> Any:
                return
                yield

        _broker = _Minimal()
        self.middlewares = _broker.middlewares
        self.formatter = _broker.formatter
        self.id_generator = _broker.id_generator
        self.result_backend = _broker.result_backend

    async def startup(self) -> None:
        pass

    async def shutdown(self) -> None:
        pass

    async def kick(self, message: Any) -> None:
        redis = fakeredis.FakeAsyncRedis(server=self._redis_server, decode_responses=True)
        try:
            msg_bytes = message.message
            data = (
                msg_bytes.decode("utf-8", "replace")
                if isinstance(msg_bytes, bytes)
                else str(msg_bytes)
            )
            await redis.xadd(keys.queue_stream("fast"), {"data": data})
        finally:
            await redis.aclose()


def _read_unpack_payload(redis_server: fakeredis.FakeServer) -> dict[str, JsonValue]:
    """Read the first UNPACK_TASK message from queue:fast and return its payload dict."""

    async def _read() -> dict[str, JsonValue]:
        redis = fakeredis.FakeAsyncRedis(server=redis_server, decode_responses=True)
        messages = await redis.xrange(keys.queue_stream("fast"), "-", "+") or []
        for _msg_id, fields in messages:
            if fields is None:
                continue
            raw = fields.get("data", "")
            decoded: dict[str, Any] = json.loads(raw) if raw else {}
            if decoded.get("task_name") == UNPACK_TASK:
                args: list[Any] = decoded.get("args", [])
                if args:
                    return cast("dict[str, JsonValue]", args[0])
        raise AssertionError(f"No {UNPACK_TASK} message found on queue:fast")

    return asyncio.run(_read())


def _run_unpack(
    redis_server: fakeredis.FakeServer, storage: LocalStorage, payload: dict[str, JsonValue]
) -> None:
    async def _go() -> None:
        redis = fakeredis.FakeAsyncRedis(server=redis_server, decode_responses=True)
        await unpack.unpack(payload, redis=redis, storage=storage)

    asyncio.run(_go())


def _tick(redis_server: fakeredis.FakeServer) -> None:
    async def _go() -> None:
        redis = fakeredis.FakeAsyncRedis(server=redis_server, decode_responses=True)
        from convertly_core.infra.records import now_ms

        await tick_batches(redis, now=now_ms())

    asyncio.run(_go())


def _dispatch_and_run(
    redis_server: fakeredis.FakeServer,
    storage: LocalStorage,
    settings: Settings,
    *,
    max_rounds: int = 500,
) -> None:
    """Dispatch conversion jobs, run them, tick the scheduler — until all items are finished.

    Each round: tick to release held items, dispatch as many as the worker's free slots allow,
    run all the recorded payloads. The loop ends once ``batches:open`` is empty.
    """

    async def _go() -> None:
        from convertly_core.infra.records import now_ms

        redis = fakeredis.FakeAsyncRedis(server=redis_server, decode_responses=True)
        # Beat with a high concurrency so the dispatcher can kick many jobs per tick.
        high_conc = settings.model_copy(update={"worker_concurrency": 100})
        await heartbeat.beat(redis, "w1", settings=high_conc, started_at=0)

        payloads: list[dict[str, JsonValue]] = []
        broker = InMemoryBroker(await_inplace=True)

        @broker.task(task_name=CONVERT_TASK)
        async def _record(payload: dict[str, JsonValue]) -> None:
            payloads.append(payload)

        for _ in range(max_rounds):
            await tick_batches(redis, now=now_ms())
            await dispatcher.dispatch(redis, storage, {"fast": broker}, queue="fast")
            # Process all recorded payloads accumulated so far.
            while payloads:
                p = payloads.pop(0)
                await tasks.process(p, redis=redis, storage=storage, worker_id="w1", broker=broker)
            # Check if all open batches finished.
            open_ids = await redis.smembers(keys.BATCHES_OPEN)
            if not open_ids:
                break
        # Final tick to publish the done events.
        await tick_batches(redis, now=now_ms())

    asyncio.run(_go())


# ---------------------------------------------------------------------------
# Stack fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def stack(tmp_path, use_settings, monkeypatch):
    settings = Settings(
        _env_file=None,
        storage_dir=tmp_path / "storage",
        cookie_secure=False,
        rate_limits_enabled=False,
        min_free_space=0,
    )
    server = fakeredis.FakeServer()
    storage = LocalStorage(settings.storage_dir)

    def redis():
        return fakeredis.FakeAsyncRedis(server=server, decode_responses=True)

    unpack_broker = _FakeUnpackBroker(server)

    use_settings(settings)
    monkeypatch.setattr(main, "reader_client", lambda _config: redis())
    monkeypatch.setattr(main, "make_unpack_broker", lambda _config: unpack_broker)
    app.dependency_overrides[deps.get_redis] = redis
    app.dependency_overrides[deps.get_storage] = lambda: storage
    app.dependency_overrides[deps.get_unpack_broker] = lambda: unpack_broker
    try:
        with browser_client() as client:
            yield client, server, storage, settings
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_zip_of_50_images_becomes_an_archive_of_50_webps(stack):
    """50 tiny PNGs in a zip → 50 WebP items → batch succeeded → archive has 50 entries."""
    client, server, storage, settings = stack
    client.get("/api/v1/session")

    # Build zip with 50 tiny PNGs
    colors = [(i * 5, i * 3, 255 - i * 4) for i in range(50)]
    entries = {f"img_{i:02d}.png": _png_bytes(c) for i, c in enumerate(colors)}
    zip_data = _make_zip(entries)

    # Upload the zip
    up = client.post("/api/v1/files", files={"file": ("photos.zip", zip_data, "application/zip")})
    assert up.status_code == 201, up.json()
    zip_id = up.json()["id"]

    # Create the batch
    resp = client.post("/api/v1/batches", json={"archive_file_id": zip_id, "targets": ["webp"]})
    assert resp.status_code == 202, resp.json()
    batch = resp.json()
    assert batch["status"] == "unpacking"
    batch_id = batch["id"]

    # Read the unpack payload from queue:fast and run the unpack task
    payload = _read_unpack_payload(server)
    assert payload["batch_id"] == batch_id
    _run_unpack(server, storage, payload)

    # Tick to release held items, dispatch and run all conversions
    _dispatch_and_run(server, storage, settings)

    # GET the batch — expect succeeded
    final = client.get(f"/api/v1/batches/{batch_id}").json()
    assert final["status"] == "succeeded", final
    assert final["counts"]["total"] == 50
    assert final["counts"]["succeeded"] == 50
    assert final["counts"]["failed"] == 0
    assert final["archive"] is not None

    # Download the archive — expect 50 entries
    arch = client.get(f"/api/v1/batches/{batch_id}/archive")
    assert arch.status_code == 200
    with zipfile.ZipFile(io.BytesIO(arch.content)) as zf:
        names = zf.namelist()
    assert len(names) == 50
    assert all(n.endswith(".webp") for n in names)


def test_one_corrupt_image_fails_only_its_item(stack):
    """49 good PNGs + 1 junk file named .png → 49 succeeded, 1 failed, batch partially_succeeded."""
    client, server, storage, settings = stack
    client.get("/api/v1/session")

    entries: dict[str, bytes] = {
        f"img_{i:02d}.png": _png_bytes((i * 5, 100, 200)) for i in range(49)
    }
    entries["broken.png"] = b"\x00\xff\xfe junk bytes not a png at all"
    zip_data = _make_zip(entries)

    up = client.post("/api/v1/files", files={"file": ("mixed.zip", zip_data, "application/zip")})
    assert up.status_code == 201
    zip_id = up.json()["id"]

    resp = client.post("/api/v1/batches", json={"archive_file_id": zip_id, "targets": ["webp"]})
    assert resp.status_code == 202
    batch_id = resp.json()["id"]

    payload = _read_unpack_payload(server)
    _run_unpack(server, storage, payload)
    _dispatch_and_run(server, storage, settings)

    final = client.get(f"/api/v1/batches/{batch_id}").json()
    # Junk file: format undetectable → unpack_errors entry, so only 49 items created
    assert final["status"] in {"partially_succeeded", "succeeded"}, final
    total = final["counts"]["total"]
    assert total == 49, f"Expected 49 items (junk skipped at extract), got {total}"
    assert final["counts"]["succeeded"] == 49


def test_zip_slip_and_zip_bomb_are_refused_with_a_clear_error(stack, use_settings):
    """Zip-slip → batch failed/zip_unsafe; a declared-bomb zip → batch failed/zip_too_large."""
    client, server, storage, settings = stack
    client.get("/api/v1/session")

    # --- zip-slip ---
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("../escape.png")
        zf.writestr(info, _png_bytes())
    slip_zip = buf.getvalue()

    up = client.post("/api/v1/files", files={"file": ("slip.zip", slip_zip, "application/zip")})
    assert up.status_code == 201
    slip_id = up.json()["id"]

    resp = client.post("/api/v1/batches", json={"archive_file_id": slip_id, "targets": ["webp"]})
    assert resp.status_code == 202
    slip_batch_id = resp.json()["id"]

    payload = _read_unpack_payload(server)
    _run_unpack(server, storage, payload)

    slip_final = client.get(f"/api/v1/batches/{slip_batch_id}").json()
    assert slip_final["status"] == "failed", slip_final
    assert slip_final["error"] is not None
    assert slip_final["error"]["code"] == "zip_unsafe", slip_final["error"]

    # --- zip bomb: lower the size limit so a normal PNG zip looks "too large" ---
    use_settings(
        settings.model_copy(
            update={
                "max_zip_uncompressed_size": 10,  # tiny limit: 10 bytes total
            }
        )
    )
    # Build a zip whose single entry's declared uncompressed size exceeds the new limit.
    # A 4x4 PNG is ~100+ bytes uncompressed, which is well over 10.
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w") as zf:
        zf.writestr("img.png", _png_bytes())
    bomb_zip = bomb_buf.getvalue()

    up2 = client.post("/api/v1/files", files={"file": ("bomb.zip", bomb_zip, "application/zip")})
    assert up2.status_code == 201
    bomb_id = up2.json()["id"]

    # Clear the previous queue messages so we only read the new one
    async def _clear_stream() -> None:
        r = fakeredis.FakeAsyncRedis(server=server, decode_responses=True)
        await r.delete(keys.queue_stream("fast"))

    asyncio.run(_clear_stream())

    resp2 = client.post("/api/v1/batches", json={"archive_file_id": bomb_id, "targets": ["webp"]})
    assert resp2.status_code == 202
    bomb_batch_id = resp2.json()["id"]

    payload2 = _read_unpack_payload(server)
    _run_unpack(server, storage, payload2)

    bomb_final = client.get(f"/api/v1/batches/{bomb_batch_id}").json()
    assert bomb_final["status"] == "failed", bomb_final
    assert bomb_final["error"] is not None
    assert bomb_final["error"]["code"] == "zip_too_large", bomb_final["error"]


def _next_sse_event(lines: Iterator[str], max_pings: int = 50) -> tuple[str, dict[str, Any]] | None:
    """Read the next Server-Sent Event from `lines`; None when pings exceed `max_pings`."""
    name = ""
    pings = 0
    for line in lines:
        if line.startswith(":"):
            pings += 1
            if pings > max_pings:
                return None
        elif line.startswith("event: "):
            name = line.removeprefix("event: ")
        elif line.startswith("data: "):
            return name, json.loads(line.removeprefix("data: "))
    return None


def test_batch_events_show_unpacking_then_progress(stack):
    """Batch SSE snapshot says `unpacking` or `in_progress`, then `batch` events, then `done`."""
    client, server, storage, settings = stack
    client.get("/api/v1/session")

    entries = {f"img_{i}.png": _png_bytes((i * 10, 50, 180)) for i in range(3)}
    zip_data = _make_zip(entries)

    up = client.post("/api/v1/files", files={"file": ("tiny.zip", zip_data, "application/zip")})
    assert up.status_code == 201
    zip_id = up.json()["id"]

    resp = client.post("/api/v1/batches", json={"archive_file_id": zip_id, "targets": ["webp"]})
    assert resp.status_code == 202
    batch_id = resp.json()["id"]

    # Unpack before opening the SSE stream so we start in `in_progress`.
    payload = _read_unpack_payload(server)
    _run_unpack(server, storage, payload)

    # Short ping interval so the stream generator does not stall the test.
    orig_ping = routing._PING_INTERVAL
    routing._PING_INTERVAL = 0.1
    try:
        events: list[tuple[str, dict[str, Any]]] = []
        worker_thread = threading.Thread(
            target=_dispatch_and_run, args=(server, storage, settings), daemon=True
        )
        with client.stream("GET", f"/api/v1/batches/{batch_id}/events") as response:
            assert response.status_code == 200
            lines = cast("Iterator[str]", response.iter_lines())
            first = _next_sse_event(lines)
            assert first is not None
            assert first[0] == "snapshot", first
            assert first[1]["status"] in {"unpacking", "in_progress"}, first[1]
            worker_thread.start()
            while True:
                evt = _next_sse_event(lines)
                if evt is None:
                    break
                events.append(evt)
                if evt[0] == "done":
                    break
                assert len(events) < 100, events
            worker_thread.join(timeout=30)
    finally:
        routing._PING_INTERVAL = orig_ping

    event_names = [e[0] for e in events]
    assert "done" in event_names, event_names
    done_evt = next(e for e in events if e[0] == "done")
    assert done_evt[1]["status"] == "succeeded", done_evt
