"""POST /v1/batches with archive_file_id: the batch is stored `unpacking`; nothing is queued.

The scheduler queues the unpack task (`scheduler/tests/test_batches.py`).
"""

import asyncio
from http import HTTPStatus

import pytest

from convertly_api.common.urls import API_V1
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


def _stored(redis, batch_id):
    return run(redis.hgetall(keys.batch(batch_id)))


def _queued(redis):
    return run(redis.xrange(keys.queue_stream("fast"), "-", "+"))


def test_zip_batch_answers_202_unpacking(client, upload_zip, redis):
    """202, status unpacking, all counts 0, items empty; stored for the scheduler, not queued."""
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
    stored = _stored(redis, body["id"])
    assert stored["status"] == "unpacking"
    assert stored["source_archive"] == upload_zip
    assert asyncio.run(redis.hgetall(keys.metrics("batches"))) == {"created|zip": "1"}
    assert "kicked_at" not in stored
    assert run(redis.sismember(keys.BATCHES_OPEN, body["id"]))
    # The API queues nothing: the scheduler kicks the unpack task on its next tick.
    assert _queued(redis) == []
    assert run(redis.keys("pending:*")) == []


def test_zip_batch_keeps_the_request_id_for_the_unpack(client, upload_zip, redis):
    """The batch names the request, so the scheduler's unpack job and the worker's logs trace it."""
    body = {"archive_file_id": upload_zip, "targets": ["jpg"]}
    response = client.post(f"{API_V1}/batches", json=body, headers={"X-Request-ID": "trace-zip-1"})
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert _stored(redis, response.json()["id"])["request_id"] == "trace-zip-1"


def test_zip_batch_pins_the_zip(client, upload_zip, redis):
    """The zip file is pinned to the batch."""
    response = submit_zip(client, upload_zip)
    batch_id = response.json()["id"]
    pins = run(redis.smembers(keys.file_unpacking(upload_zip)))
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


@pytest.mark.parametrize(
    ("options", "name"),
    [({"qualty": 80}, "options.qualty"), ({"quality": 1000}, "options.quality")],
)
def test_options_no_converter_of_the_targets_takes_are_400_at_submit(
    client, upload_zip, redis, options, name
):
    """As a file batch's: an unknown option, or a value every converter rejects, is refused."""
    response = submit_zip(client, upload_zip, options=options)

    assert response.status_code == HTTPStatus.BAD_REQUEST, response.json()
    [error] = response.json()["errors"]
    assert error["code"] == "invalid_options"
    assert error["target"]["name"] == name
    assert run(redis.keys("batch:*")) == []


def test_an_option_of_another_target_is_accepted(client, upload_zip):
    """An option that fits some target is kept for it, as in a file batch."""
    response = submit_zip(client, upload_zip, targets=["jpg", "webp"], options={"quality": 80})

    assert response.status_code == HTTPStatus.ACCEPTED, response.json()


def test_archive_file_id_with_file_ids_is_400(client, upload_zip, upload_png):
    """Cannot give both archive_file_id and file_ids — model_validator returns 400."""
    response = client.post(
        f"{API_V1}/batches",
        json={"archive_file_id": upload_zip, "file_ids": [upload_png], "targets": ["jpg"]},
    )
    assert response.status_code == HTTPStatus.BAD_REQUEST, response.json()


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
    pins = run(redis.smembers(keys.file_unpacking(upload_zip)))
    assert pins == set(), f"Unexpected pins: {pins}"


def test_idempotent_zip_submit_stores_one_batch(client, upload_zip, redis):
    """Retrying with the same Idempotency-Key returns 202 and the same, single batch."""
    body = {"archive_file_id": upload_zip, "targets": ["jpg"]}
    headers = {"Idempotency-Key": "test-idem-zip-1"}
    r1 = client.post(f"{API_V1}/batches", json=body, headers=headers)
    assert r1.status_code == HTTPStatus.ACCEPTED
    r2 = client.post(f"{API_V1}/batches", json=body, headers=headers)
    assert r2.status_code == HTTPStatus.ACCEPTED
    assert r1.json()["id"] == r2.json()["id"]
    run(redis.delete(keys.file(upload_zip)))
    expired = client.post(f"{API_V1}/batches", json=body, headers=headers)
    assert expired.status_code == HTTPStatus.NOT_FOUND
    assert run(redis.smembers(keys.BATCHES_OPEN)) == {r1.json()["id"]}


def test_limits_report_zip_settings(client):
    """GET /limits includes max_zip_uncompressed_size and max_zip_ratio."""
    response = client.get(f"{API_V1}/limits")
    assert response.status_code == HTTPStatus.OK, response.json()
    body = response.json()
    assert isinstance(body["max_zip_uncompressed_size"], int)
    assert isinstance(body["max_zip_ratio"], int)


def test_a_zip_batch_counts_against_the_open_batches_limit(
    client, upload_zip, upload_png, settings, use_settings, redis
):
    use_settings(settings.model_copy(update={"max_open_batches": 1}))
    first = submit_zip(client, upload_zip).json()
    assert run(redis.smembers(keys.batches_open_owner(first_owner(redis, first)))) == {first["id"]}

    another_zip = submit_zip(client, upload_zip)
    a_file_batch = client.post(
        f"{API_V1}/batches", json={"file_ids": [upload_png], "targets": ["jpg"]}
    )

    for refused in (another_zip, a_file_batch):
        assert refused.status_code == HTTPStatus.TOO_MANY_REQUESTS, refused.json()
        assert refused.json()["errors"][0]["code"] == "open_batches_limit"
    assert run(redis.smembers(keys.BATCHES_OPEN)) == {first["id"]}


def first_owner(redis, batch):
    return run(redis.hget(keys.batch(batch["id"]), "owner"))
