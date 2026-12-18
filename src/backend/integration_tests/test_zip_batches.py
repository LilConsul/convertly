"""Zip-batch acceptance tests: upload a zip → unpack (worker) → convert (worker) → archive.

Each test follows the same pattern as `test_end_to_end.py`: the API's TestClient on fake Redis,
a scheduler tick that queues the unpack task (the API stores the batch, it queues nothing), the
unpack task run in-process with that payload, then the scheduler dispatches the conversion jobs
and the worker's task runs them.
"""

import asyncio
import io
import json
import threading
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, cast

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
from convertly_core.infra.records import now_ms
from convertly_core.infra.storage import LocalStorage
from convertly_core.settings import Settings
from convertly_scheduler import dispatcher
from convertly_scheduler.batches import tick_batches
from convertly_worker import heartbeat, tasks, unpack
from core.tests.engine.zips import make_zip, ratio_bomb_zip
from integration_tests.conftest import browser_client

if TYPE_CHECKING:
    from collections.abc import Iterator


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


# The fast queue's broker for ticks that queue no unpack.
_IDLE = InMemoryBroker()


def _png_bytes(color: tuple[int, int, int] = (10, 200, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), color).save(buf, "PNG")
    return buf.getvalue()


def _png_header_then_garbage() -> bytes:
    """Bytes that detect as PNG (signature and IHDR) but cannot be converted."""
    return _png_bytes()[:33] + b"garbage where the image data should be"


def _kick_unpack(redis_server: fakeredis.FakeServer, batch_id: str) -> dict[str, JsonValue]:
    """Tick the scheduler's batches job once and return the unpack payload it queued for the batch."""
    payloads: list[dict[str, JsonValue]] = []
    broker = InMemoryBroker(await_inplace=True)

    @broker.task(task_name=UNPACK_TASK)
    async def _record(payload: dict[str, JsonValue]) -> None:
        payloads.append(payload)

    async def _go() -> None:
        redis = fakeredis.FakeAsyncRedis(server=redis_server, decode_responses=True)
        await tick_batches(redis, broker, now=now_ms())

    asyncio.run(_go())
    [payload] = [p for p in payloads if p["batch_id"] == batch_id]
    return payload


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
        await tick_batches(redis, _IDLE, now=now_ms())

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
            await tick_batches(redis, _IDLE, now=now_ms())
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
        await tick_batches(redis, _IDLE, now=now_ms())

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

    use_settings(settings)
    monkeypatch.setattr(main, "reader_client", lambda _config: redis())
    app.dependency_overrides[deps.get_redis] = redis
    app.dependency_overrides[deps.get_storage] = lambda: storage
    try:
        with browser_client() as client:
            yield client, server, storage, settings
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["files", "zip"])
@pytest.mark.parametrize(
    ("password", "error"), [("open-test-password", None), ("wrong-test-password", "wrong_password")]
)
def test_batch_pdf_passwords_stay_encrypted(stack, source, caplog, password, error):
    pikepdf = pytest.importorskip("pikepdf")
    client, server, storage, settings = stack
    redis = fakeredis.FakeRedis(server=server, decode_responses=True)
    sample = Path(__file__).parents[1] / "core/tests/converters/samples/user-password.pdf"
    options = {"password": password}
    client.get("/api/v1/session")
    if source == "zip":
        name, data = "locked.zip", make_zip([("locked.pdf", sample.read_bytes())])
    else:
        name, data = "locked.pdf", sample.read_bytes()
    upload = client.post("/api/v1/files", files={"file": (name, data)})
    assert upload.status_code == 201
    file_id = upload.json()["id"]
    body = (
        {"archive_file_id": file_id, "targets": ["pdf"], "options": options}
        if source == "zip"
        else {"items": [{"file_id": file_id, "targets": ["pdf"], "options": options}] * 2}
    )
    headers = {"Idempotency-Key": "unlock-batch"}
    created = client.post("/api/v1/batches", json=body, headers=headers)
    assert created.status_code == 202, created.json()
    batch_id = created.json()["id"]
    assert client.post("/api/v1/batches", json=body, headers=headers).json()["id"] == batch_id
    options["password"] = "changed-test-password"
    replayed = client.post("/api/v1/batches", json=body, headers=headers)
    assert replayed.status_code == 202
    assert replayed.json()["id"] == batch_id
    batch_key = keys.batch(batch_id)
    if source == "zip":
        assert redis.hexists(batch_key, "sealed_secrets")
        payload = _kick_unpack(server, batch_id)
        assert password not in json.dumps(payload)
        _run_unpack(server, storage, payload)
        assert not redis.hexists(batch_key, "sealed_secrets")
    assert password not in str(redis.hgetall(batch_key))

    [item_id] = redis.lrange(keys.batch_items(batch_id), 0, -1)
    conv_key = keys.conv(str(item_id))
    assert redis.hexists(conv_key, "sealed_secrets")
    assert password not in str(redis.hgetall(conv_key))
    _dispatch_and_run(server, storage, settings)
    finished = client.get(created.headers["location"])
    [item] = finished.json()["items"]["items"]
    assert item["options"] == {}
    assert not redis.hexists(conv_key, "sealed_secrets")
    assert password not in created.text + finished.text + caplog.text
    if error is None:
        assert finished.json()["status"] == "succeeded", finished.json()
        download = client.get(f"{item['result']['href']}/content")
        with pikepdf.Pdf.open(io.BytesIO(download.content)) as pdf:
            assert not pdf.is_encrypted
    else:
        assert finished.json()["status"] == "failed"
        assert item["errors"][0]["code"] == error


def test_zip_of_50_images_becomes_an_archive_of_50_webps(stack):
    """50 tiny PNGs in a zip → 50 WebP items → batch succeeded → archive has 50 entries."""
    client, server, storage, settings = stack
    client.get("/api/v1/session")

    # Build zip with 50 tiny PNGs
    colors = [(i * 5, i * 3, 255 - i * 4) for i in range(50)]
    entries = {f"img_{i:02d}.png": _png_bytes(c) for i, c in enumerate(colors)}
    zip_data = make_zip(list(entries.items()))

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

    # A scheduler tick queues the unpack task; run it
    payload = _kick_unpack(server, batch_id)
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
    """49 good PNGs + 1 PNG-looking file that cannot be converted: one item fails, 49 WebPs."""
    client, server, storage, settings = stack
    client.get("/api/v1/session")

    entries = {f"img_{i:02d}.png": _png_bytes((i * 5, 100, 200)) for i in range(49)}
    entries["broken.png"] = _png_header_then_garbage()
    zip_data = make_zip(list(entries.items()))

    up = client.post("/api/v1/files", files={"file": ("mixed.zip", zip_data, "application/zip")})
    assert up.status_code == 201
    zip_id = up.json()["id"]

    resp = client.post("/api/v1/batches", json={"archive_file_id": zip_id, "targets": ["webp"]})
    assert resp.status_code == 202
    batch_id = resp.json()["id"]

    payload = _kick_unpack(server, batch_id)
    _run_unpack(server, storage, payload)
    _dispatch_and_run(server, storage, settings)

    final = client.get(f"/api/v1/batches/{batch_id}").json()
    # The file detects as a PNG, so it becomes an item; converting it fails.
    assert final["status"] == "partially_succeeded", final
    assert final["counts"]["total"] == 50
    assert final["counts"]["succeeded"] == 49
    assert final["counts"]["failed"] == 1
    arch = client.get(f"/api/v1/batches/{batch_id}/archive")
    assert arch.status_code == 200
    with zipfile.ZipFile(io.BytesIO(arch.content)) as zf:
        names = zf.namelist()
    assert len(names) == 49
    assert all(n.endswith(".webp") for n in names)


def test_zip_slip_and_zip_bomb_are_refused_with_a_clear_error(stack):
    """Zip-slip → batch failed/zip_unsafe; a ratio bomb → batch failed/zip_too_large."""
    client, server, storage, _settings = stack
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

    payload = _kick_unpack(server, slip_batch_id)
    _run_unpack(server, storage, payload)

    slip_final = client.get(f"/api/v1/batches/{slip_batch_id}").json()
    assert slip_final["status"] == "failed", slip_final
    assert slip_final["error"] is not None
    assert slip_final["error"]["code"] == "zip_unsafe", slip_final["error"]

    # --- zip bomb: 8 MiB of zeros deflate to a few KiB, far over the default ratio limit ---
    up2 = client.post(
        "/api/v1/files", files={"file": ("bomb.zip", ratio_bomb_zip(), "application/zip")}
    )
    assert up2.status_code == 201
    bomb_id = up2.json()["id"]

    resp2 = client.post("/api/v1/batches", json={"archive_file_id": bomb_id, "targets": ["webp"]})
    assert resp2.status_code == 202
    bomb_batch_id = resp2.json()["id"]

    payload2 = _kick_unpack(server, bomb_batch_id)
    _run_unpack(server, storage, payload2)

    bomb_final = client.get(f"/api/v1/batches/{bomb_batch_id}").json()
    assert bomb_final["status"] == "failed", bomb_final
    assert bomb_final["error"] is not None
    assert bomb_final["error"]["code"] == "zip_too_large", bomb_final["error"]


def _next_sse_event(
    lines: Iterator[str], max_pings: int = 50
) -> tuple[str, dict[str, JsonValue]] | None:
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
            return name, cast("dict[str, JsonValue]", json.loads(line.removeprefix("data: ")))
    return None


def _unpack_then_convert(
    server: fakeredis.FakeServer, storage: LocalStorage, settings: Settings, batch_id: str
) -> None:
    """What the scheduler and worker do for a new zip batch: queue and unpack it, then convert."""
    payload = _kick_unpack(server, batch_id)
    _run_unpack(server, storage, payload)
    _dispatch_and_run(server, storage, settings)


def test_batch_events_show_unpacking_then_progress(stack):
    """The event stream opened before the unpack: `unpacking` snapshot, `batch` events, `done`."""
    client, server, storage, settings = stack
    client.get("/api/v1/session")

    entries = {f"img_{i}.png": _png_bytes((i * 10, 50, 180)) for i in range(3)}
    zip_data = make_zip(list(entries.items()))

    up = client.post("/api/v1/files", files={"file": ("tiny.zip", zip_data, "application/zip")})
    assert up.status_code == 201
    zip_id = up.json()["id"]

    resp = client.post("/api/v1/batches", json={"archive_file_id": zip_id, "targets": ["webp"]})
    assert resp.status_code == 202
    batch_id = resp.json()["id"]

    # Short ping interval so the stream generator does not stall the test.
    orig_ping = routing._PING_INTERVAL
    routing._PING_INTERVAL = 0.1
    try:
        events: list[tuple[str, dict[str, JsonValue]]] = []
        worker_thread = threading.Thread(
            target=_unpack_then_convert, args=(server, storage, settings, batch_id), daemon=True
        )
        with client.stream("GET", f"/api/v1/batches/{batch_id}/events") as response:
            assert response.status_code == 200
            lines = cast("Iterator[str]", response.iter_lines())
            first = _next_sse_event(lines)
            assert first is not None
            assert first[0] == "snapshot", first
            assert first[1]["status"] == "unpacking", first[1]  # the worker has not started yet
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
    assert event_names[-1] == "done", event_names
    assert "batch" in event_names, event_names
    assert set(event_names[:-1]) == {"batch"}, event_names
    assert events[-1][1]["status"] == "succeeded", events[-1]
