"""POST /v1/batches with archive_file_id: a zip batch that gets unpacked by the worker."""

import asyncio
import json
from http import HTTPStatus

import pytest

from convertly_api.common.urls import API_V1
from convertly_core.engine.jobs import UNPACK_TASK
from convertly_core.infra import keys


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def upload_zip(client, make_png):
    """Upload a minimal zip file and return its file id."""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("photo.png", make_png())
    buf.seek(0)
    response = client.post(
        f"{API_V1}/files",
        files={"file": ("archive.zip", buf.getvalue(), "application/zip")},
    )
    assert response.status_code in (HTTPStatus.CREATED, HTTPStatus.OK), response.json()
    return response.json()["id"]


@pytest.fixture
def upload_png(client, make_png):
    """Upload a PNG file and return its id."""
    response = client.post(
        f"{API_V1}/files",
        files={"file": ("photo.png", make_png(), "image/png")},
    )
    assert response.status_code in (HTTPStatus.CREATED, HTTPStatus.OK), response.json()
    return response.json()["id"]


def submit_zip(client, archive_file_id, targets=None, **kwargs):
    body = {"archive_file_id": archive_file_id, "targets": targets or ["jpg"], **kwargs}
    return client.post(f"{API_V1}/batches", json=body)


def _read_queue_messages(redis):
    """Return all raw messages on queue:fast."""
    return run(redis.xrange(keys.queue_stream("fast"), "-", "+"))


def _decode_message(msg):
    """Decode a taskiq message from an XSTREAM entry dict."""
    data = msg[1].get("data", "")
    return json.loads(data) if data else {}


def test_zip_batch_answers_202_unpacking(client, upload_zip, redis):
    """202, status unpacking, all counts 0, items empty, one message on queue:fast."""
    response = submit_zip(client, upload_zip)
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    body = response.json()
    assert body["status"] == "unpacking"
    # All counts are 0 (items created by worker, not yet)
    for key in ("total", "held", "queued", "running", "succeeded", "failed", "cancelled"):
        assert body["counts"][key] == 0
    assert body["items"]["items"] == []
    # Location header present
    assert response.headers["Location"] == f"{API_V1}/batches/{body['id']}"
    # Exactly one message on queue:fast
    messages = _read_queue_messages(redis)
    assert len(messages) == 1, f"Expected 1 message on queue:fast, got {messages}"
    # Message carries the right task name and batch_id
    decoded = _decode_message(messages[0])
    assert decoded.get("task_name") == UNPACK_TASK
    args = decoded.get("args", [])
    assert len(args) == 1
    assert args[0]["batch_id"] == body["id"]
    # Nothing on pending: (not a normal conversion)
    assert run(redis.keys("pending:*")) == []


def test_zip_batch_unpack_message_carries_the_request_id(client, upload_zip, redis):
    """The unpack message names the request, so the worker's log lines can be traced."""
    body = {"archive_file_id": upload_zip, "targets": ["jpg"]}
    response = client.post(f"{API_V1}/batches", json=body, headers={"X-Request-ID": "trace-zip-1"})
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    [message] = _read_queue_messages(redis)
    assert _decode_message(message)["args"][0]["request_id"] == "trace-zip-1"


def test_zip_batch_pins_the_zip(client, upload_zip, redis):
    """The zip file is pinned to the batch."""
    response = submit_zip(client, upload_zip)
    batch_id = response.json()["id"]
    pins = run(redis.smembers(keys.file_pins(upload_zip)))
    assert batch_id in pins


def test_zip_batch_is_accepted_at_the_active_limit(client, upload_zip, settings, use_settings):
    """Creating a zip batch does not count against active conversions."""
    use_settings(settings.model_copy(update={"max_active_conversions": 0}))
    response = submit_zip(client, upload_zip)
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert response.json()["status"] == "unpacking"


def test_non_zip_archive_is_400_invalid_field(client, upload_png):
    """A file that is not a zip gives 400 invalid_field on archive_file_id."""
    response = submit_zip(client, upload_png)
    assert response.status_code == HTTPStatus.BAD_REQUEST, response.json()
    errors = response.json()["errors"]
    assert errors[0]["code"] == "invalid_field"
    assert errors[0]["target"]["name"] == "archive_file_id"


def test_unknown_target_is_400_unsupported(client, upload_zip):
    """A target with no source converters is 400 unsupported."""
    response = submit_zip(client, upload_zip, targets=["__no_such_format__"])
    assert response.status_code == HTTPStatus.BAD_REQUEST, response.json()
    errors = response.json()["errors"]
    assert errors[0]["code"] == "unsupported"


def test_archive_file_id_with_file_ids_is_400(client, upload_zip, upload_png):
    """Cannot give both archive_file_id and file_ids — model_validator returns 400."""
    response = client.post(
        f"{API_V1}/batches",
        json={"archive_file_id": upload_zip, "file_ids": [upload_png], "targets": ["jpg"]},
    )
    assert response.status_code == HTTPStatus.BAD_REQUEST, response.json()


def test_failed_kick_is_503_and_fails_the_batch(client, upload_zip, redis, monkeypatch):
    """When kick_unpack raises SendTaskError the batch is failed; GET confirms the state."""
    from taskiq.exceptions import SendTaskError

    import convertly_api.batches.service as svc

    async def _raise(*_args, **_kwargs):
        raise SendTaskError

    monkeypatch.setattr(svc, "kick_unpack", _raise)
    response = submit_zip(client, upload_zip)
    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE, response.json()

    # Find the batch that was stored (filter out :events, :items, :held keys)
    batch_keys = run(redis.keys("batch:*"))
    batch_ids = [
        k.removeprefix("batch:") for k in batch_keys if ":" not in k.removeprefix("batch:")
    ]
    assert len(batch_ids) == 1
    bid = batch_ids[0]

    # GET the batch and confirm it is failed with service_unavailable
    get_resp = client.get(f"{API_V1}/batches/{bid}")
    assert get_resp.status_code == HTTPStatus.OK, get_resp.json()
    batch_body = get_resp.json()
    assert batch_body["status"] == "failed"
    assert batch_body["error"]["code"] == "service_unavailable"

    # Zip pin must be released and batch removed from batches:open
    pins = run(redis.smembers(keys.file_pins(upload_zip)))
    assert bid not in pins
    open_set = run(redis.smembers(keys.BATCHES_OPEN))
    assert bid not in open_set


def test_unknown_archive_id_is_404(client):
    """An archive_file_id that does not exist returns 404."""
    response = client.post(
        f"{API_V1}/batches",
        json={"archive_file_id": "00000000000000000000000000", "targets": ["jpg"]},
    )
    assert response.status_code == HTTPStatus.NOT_FOUND, response.json()


def test_another_sessions_zip_is_404(client, upload_zip, redis):
    """A zip uploaded by session A cannot be used as archive_file_id by session B."""
    # Clear cookies: the next request starts a new anonymous session (session B).
    client.cookies.clear()
    response = submit_zip(client, upload_zip)
    assert response.status_code == HTTPStatus.NOT_FOUND, response.json()
    # Nothing was stored: no batch key, zip still not pinned to any batch
    batch_keys = run(redis.keys("batch:*"))
    assert batch_keys == [], f"Unexpected batch keys: {batch_keys}"
    pins = run(redis.smembers(keys.file_pins(upload_zip)))
    assert pins == set(), f"Unexpected pins: {pins}"


def test_idempotent_zip_submit_leaves_one_message(client, upload_zip, redis):
    """Retrying with the same Idempotency-Key returns 202 and leaves exactly one queue message."""
    body = {"archive_file_id": upload_zip, "targets": ["jpg"]}
    headers = {"Idempotency-Key": "test-idem-zip-1"}
    r1 = client.post(f"{API_V1}/batches", json=body, headers=headers)
    assert r1.status_code == HTTPStatus.ACCEPTED
    r2 = client.post(f"{API_V1}/batches", json=body, headers=headers)
    assert r2.status_code == HTTPStatus.ACCEPTED
    assert r1.json()["id"] == r2.json()["id"]
    messages = _read_queue_messages(redis)
    assert len(messages) == 1, f"Expected 1 message after retry, got {messages}"


def test_limits_report_zip_settings(client):
    """GET /limits includes max_zip_uncompressed_size and max_zip_ratio."""
    response = client.get(f"{API_V1}/limits")
    assert response.status_code == HTTPStatus.OK, response.json()
    body = response.json()
    assert isinstance(body["max_zip_uncompressed_size"], int)
    assert isinstance(body["max_zip_ratio"], int)
