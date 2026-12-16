"""POST /v1/batches with archive_file_id: a zip batch that gets unpacked by the worker."""

import asyncio
from http import HTTPStatus

import pytest

from convertly_api.common.urls import API_V1
from convertly_core.infra import keys


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def upload_zip(client, make_png):
    """Upload a minimal zip file (not a real zip, but format=zip is what matters)."""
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


def test_zip_batch_answers_202_unpacking(client, upload_zip, redis):
    """202, status unpacking, all counts 0, items empty, one message on queue:fast."""
    response = submit_zip(client, upload_zip)
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    body = response.json()
    assert body["status"] == "unpacking"
    # All counts are 0 (items created by worker, not yet)
    assert body["counts"]["total"] == 0
    assert body["counts"]["held"] == 0
    assert body["counts"]["queued"] == 0
    assert body["counts"]["running"] == 0
    assert body["counts"]["succeeded"] == 0
    assert body["counts"]["failed"] == 0
    assert body["counts"]["cancelled"] == 0
    assert body["items"]["items"] == []
    # Location header present
    assert response.headers["Location"] == f"{API_V1}/batches/{body['id']}"
    # One message on queue:fast with the batch id in the payload
    messages = run(redis.xrange(keys.queue_stream("fast"), "-", "+"))
    assert len(messages) == 1, f"Expected 1 message on queue:fast, got {messages}"
    # Taskiq encodes the message; check the batch id appears in the message data
    msg_data = str(messages[0][1])
    assert body["id"] in msg_data
    # Nothing on pending: (not a normal conversion)
    pending_keys = run(redis.keys("pending:*"))
    assert pending_keys == []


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


def test_archive_file_id_with_file_ids_is_422(client, upload_zip, upload_png):
    """Cannot give both archive_file_id and file_ids."""
    response = client.post(
        f"{API_V1}/batches",
        json={"archive_file_id": upload_zip, "file_ids": [upload_png], "targets": ["jpg"]},
    )
    # Pydantic validation error (model_validator) should be 400
    assert response.status_code == HTTPStatus.BAD_REQUEST, response.json()


def test_failed_kick_is_503_and_fails_the_batch(client, upload_zip, redis, monkeypatch):
    """When kick_unpack raises SendTaskError, the batch is failed with service_unavailable."""
    from taskiq.exceptions import SendTaskError

    import convertly_api.batches.service as svc

    async def _raise(*_args, **_kwargs):
        raise SendTaskError

    monkeypatch.setattr(svc, "kick_unpack", _raise)
    response = submit_zip(client, upload_zip)
    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE, response.json()
    # GET should show batch as failed with service_unavailable
    # Find the batch in redis
    batch_keys = run(redis.keys("batch:*"))
    # Filter out :events, :items, :held keys
    batch_ids = [
        k.removeprefix("batch:") for k in batch_keys if ":" not in k.removeprefix("batch:")
    ]
    assert len(batch_ids) == 1
    bid = batch_ids[0]
    batch_data = run(redis.hgetall(f"batch:{bid}"))
    assert batch_data["status"] == "failed"
    import json

    error = json.loads(batch_data["error"])
    assert error["code"] == "service_unavailable"


def test_limits_report_zip_settings(client):
    """GET /limits includes max_zip_uncompressed_size and max_zip_ratio."""
    response = client.get(f"{API_V1}/limits")
    assert response.status_code == HTTPStatus.OK, response.json()
    body = response.json()
    assert "max_zip_uncompressed_size" in body
    assert "max_zip_ratio" in body
    assert isinstance(body["max_zip_uncompressed_size"], int)
    assert isinstance(body["max_zip_ratio"], int)
