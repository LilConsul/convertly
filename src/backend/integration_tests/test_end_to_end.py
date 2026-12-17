"""Upload -> convert -> worker -> status -> download, in process: the API's TestClient on fake
Redis, with the worker's task called directly on the job the scheduler dispatched.
"""

import asyncio
import io
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import fakeredis
import pytest
from fastapi import routing
from PIL import Image
from pydantic import JsonValue, SecretStr
from taskiq import InMemoryBroker

from convertly_api import main
from convertly_api.common import dependencies as deps
from convertly_api.main import app
from convertly_core.engine.jobs import CONVERT_TASK
from convertly_core.infra import job_secrets, keys
from convertly_core.infra.storage import LocalStorage
from convertly_core.settings import Settings
from convertly_scheduler import dispatcher
from convertly_worker import heartbeat, tasks
from integration_tests.conftest import browser_client

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def stack(tmp_path, use_settings, monkeypatch):
    settings = Settings(
        _env_file=None,
        storage_dir=tmp_path / "storage",
        cookie_secure=False,
        rate_limits_enabled=False,
        min_free_space=0,  # never depend on the runner's free disk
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
            yield client, redis, storage, settings
    finally:
        app.dependency_overrides.clear()


def test_upload_convert_poll_download(stack):
    client, redis, storage, settings = stack
    asyncio.run(heartbeat.beat(redis(), "w1", settings=settings, started_at=0))
    assert client.get("/api/v1/ready").status_code == 200
    client.get("/api/v1/session")
    png = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 200, 30)).save(png, "PNG")

    upload = client.post("/api/v1/files", files={"file": ("cat.png", png.getvalue())})
    assert upload.status_code == 201
    created = client.post(
        "/api/v1/conversions",
        json={"file_id": upload.json()["id"], "targets": ["jpg"], "options": {"quality": 70}},
    )
    assert created.status_code == 202
    location = created.headers["location"]
    queued = client.get(location).json()
    assert queued["status"] == "not_started"
    assert queued["queue"] == {"name": "fast", "position": None}

    asyncio.run(dispatcher.write_positions(redis(), queue="fast"))
    assert client.get(location).json()["queue"] == {"name": "fast", "position": 1}

    # The scheduler kicks the pending job; the worker runs what was kicked.
    payloads: list[dict[str, JsonValue]] = []
    broker = InMemoryBroker(await_inplace=True)

    @broker.task(task_name=CONVERT_TASK)
    async def record(payload: dict[str, JsonValue]) -> None:
        payloads.append(payload)

    kicked = asyncio.run(dispatcher.dispatch(redis(), storage, {"fast": broker}, queue="fast"))
    assert kicked == 1
    [payload] = payloads
    asyncio.run(
        tasks.process(payload, redis=redis(), storage=storage, worker_id="w1", broker=broker)
    )

    status = client.get(location).json()
    assert status["status"] == "succeeded"
    assert status["errors"] == []
    assert status["queue"]["position"] is None  # cleared when the job started
    download = client.get(f"{status['result']['href']}/content")
    assert download.status_code == 200
    assert download.content[:2] == b"\xff\xd8"
    assert 'filename="cat.jpg"' in download.headers["content-disposition"]
    assert Image.open(io.BytesIO(download.content)).size == (8, 8)
    assert asyncio.run(redis().smembers(f"file:{upload.json()['id']}:pins")) == set()


def test_upload_convert_streams_progress(stack, monkeypatch):
    client, redis, storage, settings = stack
    # An idle stream pings, so every read stays bounded.
    monkeypatch.setattr(routing, "_PING_INTERVAL", 0.2)
    asyncio.run(heartbeat.beat(redis(), "w1", settings=settings, started_at=0))
    client.get("/api/v1/session")
    png = io.BytesIO()
    Image.new("RGB", (8, 8), (10, 200, 30)).save(png, "PNG")
    upload = client.post("/api/v1/files", files={"file": ("cat.png", png.getvalue())})
    created = client.post(
        "/api/v1/conversions", json={"file_id": upload.json()["id"], "targets": ["jpg"]}
    )
    assert created.status_code == 202
    conv_id = created.json()["id"]

    payloads: list[dict[str, JsonValue]] = []
    broker = InMemoryBroker(await_inplace=True)

    @broker.task(task_name=CONVERT_TASK)
    async def record(payload: dict[str, JsonValue]) -> None:
        payloads.append(payload)

    with client.stream("GET", f"/api/v1/conversions/{conv_id}/events") as response:
        assert response.status_code == 200
        lines = cast("Iterator[str]", response.iter_lines())

        def next_event() -> tuple[str, dict[str, Any]]:
            name: str = ""
            pings = 0
            for line in lines:
                if line.startswith(":"):
                    pings += 1
                    assert pings <= 25, "no event arrived"
                elif line.startswith("event: "):
                    name = line.removeprefix("event: ")
                elif line.startswith("data: "):
                    payload = json.loads(line.removeprefix("data: "))
                    return name, payload
            raise AssertionError("stream ended early")

        events = [next_event()]  # the snapshot, before any work happens
        kicked = asyncio.run(dispatcher.dispatch(redis(), storage, {"fast": broker}, queue="fast"))
        assert kicked == 1
        asyncio.run(
            tasks.process(
                payloads[0], redis=redis(), storage=storage, worker_id="w1", broker=broker
            )
        )
        while events[-1][0] != "done":
            assert len(events) < 50, events
            events.append(next_event())
        pings = 0
        for line in lines:  # the server closes the stream after done; idle pings must not go on
            assert not line.startswith("event: "), line
            pings += line.startswith(":")
            assert pings <= 25, "the stream did not close after done"

    assert events[0][0] == "snapshot"
    assert events[-1][1]["status"] == "succeeded"
    progress = [data for name, data in events if name == "progress"]
    assert progress
    percents = [p["percent"] for p in progress if isinstance(p["percent"], int)]
    assert percents == sorted(percents)
    assert "packaging" in [p["stage"] for p in progress]


_PDF_SAMPLE = Path(__file__).parents[1] / "core/tests/converters/samples/user-password.pdf"
_PDF_PASSWORD = "open-test-password"


@pytest.mark.parametrize(
    ("password", "error"),
    [(None, "password_required"), ("wrong-test-password", "wrong_password"), (_PDF_PASSWORD, None)],
)
def test_queued_pdf_passwords_stay_out_of_records_jobs_responses_and_logs(
    stack, caplog, monkeypatch, password, error
):
    pikepdf = pytest.importorskip("pikepdf")
    client, redis, storage, settings = stack
    caplog.set_level("DEBUG")
    asyncio.run(heartbeat.beat(redis(), "w1", settings=settings, started_at=0))
    client.get("/api/v1/session")
    upload = client.post("/api/v1/files", files={"file": ("locked.pdf", _PDF_SAMPLE.read_bytes())})
    assert upload.status_code == 201
    body = {"file_id": upload.json()["id"], "targets": ["pdf"]}
    if password is not None:
        body["options"] = {"password": password}
    idem = {"Idempotency-Key": "pdf-unlock"}
    created = client.post("/api/v1/conversions", json=body, headers=idem)
    assert created.status_code == 202
    assert created.json()["options"] == {}
    conv_id = created.json()["id"]
    assert client.post("/api/v1/conversions", json=body, headers=idem).json()["id"] == conv_id
    secret_key = keys.secret(conv_id)
    if password is not None:
        assert 0 < asyncio.run(redis().ttl(secret_key)) <= 900
        assert password not in str(asyncio.run(redis().get(secret_key)))
        assert password not in str(asyncio.run(redis().hgetall(keys.conv(conv_id))))

    payloads: list[dict[str, JsonValue]] = []
    broker = InMemoryBroker(await_inplace=True)

    @broker.task(task_name=CONVERT_TASK)
    async def record(payload: dict[str, JsonValue]) -> None:
        payloads.append(payload)

    assert asyncio.run(dispatcher.dispatch(redis(), storage, {"fast": broker}, queue="fast")) == 1
    [payload] = payloads
    assert payload["options"] == {}
    worker_settings = settings.model_copy(update={"session_secret": SecretStr("w" * 32)})
    with monkeypatch.context() as worker:
        worker.setattr(job_secrets, "settings", worker_settings)
        asyncio.run(
            tasks.process(payload, redis=redis(), storage=storage, worker_id="w1", broker=broker)
        )
    finished = client.get(created.headers["location"])
    assert finished.json()["options"] == {}
    assert not asyncio.run(redis().exists(secret_key))
    if error is not None:
        assert finished.json()["status"] == "failed"
        assert finished.json()["errors"][0]["code"] == error
    else:
        assert finished.json()["status"] == "succeeded"
        download = client.get(f"{finished.json()['result']['href']}/content")
        with pikepdf.Pdf.open(io.BytesIO(download.content)) as pdf:
            assert not pdf.is_encrypted
        # A previous authenticated unlock must not satisfy a new request with a wrong password.
        bad = {**body, "options": {"password": "other-test-password"}}
        assert client.post("/api/v1/conversions", json=bad, headers=idem).status_code == 409
        assert client.post("/api/v1/conversions", json=bad).json()["id"] != conv_id
    if password is not None:
        assert password not in created.text + finished.text + json.dumps(payload) + caplog.text


def test_cancelling_a_queued_pdf_removes_its_secret(stack):
    client, redis, _, _ = stack
    client.get("/api/v1/session")
    upload = client.post("/api/v1/files", files={"file": ("locked.pdf", _PDF_SAMPLE.read_bytes())})
    created = client.post(
        "/api/v1/conversions",
        json={
            "file_id": upload.json()["id"],
            "targets": ["pdf"],
            "options": {"password": _PDF_PASSWORD},
        },
    )
    assert created.status_code == 202
    key = keys.secret(created.json()["id"])
    assert asyncio.run(redis().exists(key))
    cancelled = client.delete(created.headers["location"])
    assert cancelled.json()["status"] == "cancelled"
    assert not asyncio.run(redis().exists(key))


@pytest.mark.parametrize("headers", [{}, {"Idempotency-Key": "invalid-pdf-option"}])
def test_invalid_unicode_in_pdf_password_is_a_public_input_error(stack, headers):
    client, _, _, _ = stack
    client.get("/api/v1/session")
    upload = client.post("/api/v1/files", files={"file": ("locked.pdf", _PDF_SAMPLE.read_bytes())})
    headers = {"Content-Type": "application/json", **headers}
    response = client.post(
        "/api/v1/conversions",
        headers=headers,
        content=json.dumps(
            {
                "file_id": upload.json()["id"],
                "targets": ["pdf"],
                "options": {"password": "test-password\ud800"},
            }
        ),
    )
    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "invalid_options"
    assert "test-password" not in response.text
