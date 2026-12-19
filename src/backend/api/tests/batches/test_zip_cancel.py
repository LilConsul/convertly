"""DELETE /v1/batches/{id} on a zip batch: end it while unpacking, release the extracted files."""

import asyncio
import io
import zipfile
from http import HTTPStatus

import pytest

from convertly_api.batches import service
from convertly_api.common.urls import API_V1
from convertly_core.infra import keys
from convertly_core.infra.items import entry_file_id
from convertly_core.infra.records import FileRecord, now_ms


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def zip_batch(client, make_png):
    """A zip batch just submitted (``unpacking``): its BatchOut body and the zip's file id."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("photo.png", make_png())
    upload = client.post(
        f"{API_V1}/files", files={"file": ("photos.zip", buf.getvalue(), "application/zip")}
    )
    archive_id = upload.json()["id"]
    response = client.post(
        f"{API_V1}/batches", json={"archive_file_id": archive_id, "targets": ["jpg"]}
    )
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    return response.json(), archive_id


def seed_extracted(redis, batch_id: str, count: int) -> list[str]:
    """What the worker leaves behind: `count` uploads under the derived ids, then ``in_progress``."""
    owner = run(redis.hget(keys.batch(batch_id), "owner"))
    ids = []
    for i in range(count):
        file_id = entry_file_id(batch_id, i)
        record = FileRecord(
            id=file_id,
            owner=owner,
            name=f"photos/{i}.png",
            size=10,
            format="png",
            sha256=f"{i:064x}",
            created_at=now_ms(),
            expires_at=now_ms() + 60_000,
            kind="upload",
            batch=batch_id,
        )
        run(redis.hset(keys.file(file_id), mapping=record.to_hash()))
        ids.append(file_id)
    run(redis.hset(keys.batch(batch_id), mapping={"status": "in_progress", "extracted": count}))
    return ids


def test_delete_while_unpacking_cancels(client, zip_batch, redis):
    batch, archive_id = zip_batch
    assert batch["status"] == "unpacking"
    assert batch["id"] in run(redis.smembers(keys.file_unpacking(archive_id)))
    key = keys.batch(batch["id"])
    run(redis.hset(key, "sealed_secrets", "encrypted-options"))

    response = client.delete(f"{API_V1}/batches/{batch['id']}")

    assert response.status_code == HTTPStatus.OK
    assert response.json()["status"] == "cancelled"
    assert run(redis.hget(key, "status")) == "cancelled"
    assert not run(redis.hexists(key, "sealed_secrets"))
    assert run(redis.smembers(keys.file_unpacking(archive_id))) == set()
    assert batch["id"] not in run(redis.smembers(keys.BATCHES_OPEN))
    owner = run(redis.hget(keys.batch(batch["id"]), "owner"))
    assert batch["id"] not in run(redis.smembers(keys.batches_open_owner(owner)))
    events = run(redis.xrange(keys.batch_events(batch["id"]), "-", "+"))
    assert [fields["event"] for _, fields in events] == ["done"]
    assert run(redis.exists(keys.file(archive_id))) == 1  # the user's own upload stays


def test_delete_releases_extracted_files_nothing_pins(client, zip_batch, redis):
    batch, archive_id = zip_batch
    free, pinned = seed_extracted(redis, batch["id"], 2)
    run(redis.sadd(keys.file_pins(pinned), "running-item"))

    response = client.delete(f"{API_V1}/batches/{batch['id']}")

    assert response.status_code == HTTPStatus.OK
    assert run(redis.exists(keys.file(free))) == 0
    assert run(redis.exists(keys.file(pinned))) == 1  # left to the expiry sweep
    assert run(redis.exists(keys.file(archive_id))) == 1


def test_delete_while_unpacking_releases_the_extracted_files_once(
    client, zip_batch, redis, monkeypatch
):
    batch, _ = zip_batch
    extracted = seed_extracted(redis, batch["id"], 2)
    run(redis.hset(keys.batch(batch["id"]), "status", "unpacking"))
    calls = []

    async def counted(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(service, "release_extracted", counted)

    response = client.delete(f"{API_V1}/batches/{batch['id']}")

    assert response.status_code == HTTPStatus.OK
    assert response.json()["status"] == "cancelled"
    assert [run(redis.exists(keys.file(file_id))) for file_id in extracted] == [0, 0]
    assert calls == []  # end_unpacking released them; the cancel does not again
