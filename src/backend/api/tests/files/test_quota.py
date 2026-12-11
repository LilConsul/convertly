"""The per-session storage quota on upload: checked before the body and again after it."""

import hashlib

import fakeredis
import pytest

from convertly_api.files.uploads import MULTIPART_OVERHEAD
from convertly_core.infra import keys
from convertly_core.settings import Settings
from integration_tests.conftest import browser_client

QUOTA = 10
BOUNDARY = "quota-boundary"
MULTIPART = {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        storage_dir=tmp_path / "storage",
        cookie_secure=False,
        rate_limits_enabled=False,
        min_free_space=0,  # never depend on the runner's free disk
        session_storage_quota=QUOTA,
        max_upload_size=8,
    )


@pytest.fixture
def sync_redis(redis_server):
    return fakeredis.FakeRedis(server=redis_server, decode_responses=True)


@pytest.fixture
def owner(client, sync_redis):
    """Start the client's session and return its owner."""
    assert client.get("/api/v1/session").status_code == 200
    (session_key,) = sync_redis.keys("session:*")
    return session_key.removeprefix("session:")


def upload(client, data, name="notes.txt"):
    return client.post("/api/v1/files", files={"file": (name, data, "application/octet-stream")})


def used(sync_redis, owner):
    return int(sync_redis.hget(keys.quota(owner), "bytes") or 0)


def exploding():
    raise AssertionError("the body was read")
    yield b""  # pragma: no cover - makes this a generator


def multipart_chunks(data, *, between=None):
    """A multipart body as a generator (sent chunked); `between` runs mid-body."""
    yield (
        f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n\r\n'
    ).encode()
    if between is not None:
        between()
    yield data
    yield f"\r\n--{BOUNDARY}--\r\n".encode()


def assert_refused(response):
    assert response.status_code == 413
    assert response.json()["errors"][0]["code"] == "storage_quota_exceeded"


def test_declared_size_over_quota_is_413_before_body(client, sync_redis, owner):
    sync_redis.hset(keys.quota(owner), "bytes", QUOTA - 1)
    # Within the size limit (8 bytes plus framing), but not within the room the session has left.
    declared = 8 + MULTIPART_OVERHEAD

    response = client.post(
        "/api/v1/files",
        content=exploding(),
        headers={**MULTIPART, "Content-Length": str(declared)},
    )

    assert_refused(response)


def test_chunked_upload_without_room_for_the_limit_is_413_before_body(client, sync_redis, owner):
    sync_redis.hset(keys.quota(owner), "bytes", QUOTA - 8 + 1)

    response = client.post("/api/v1/files", content=exploding(), headers=MULTIPART)

    assert_refused(response)


def test_upload_over_quota_after_stream(client, sync_redis, owner, storage):
    assert upload(client, b"first!").status_code == 201

    response = upload(client, b"second")

    assert_refused(response)
    sha = hashlib.sha256(b"second").hexdigest()
    assert len(sync_redis.keys("file:*")) == 1
    assert not sync_redis.exists(keys.blob(sha))
    # The new blob is on disk but nothing references it: the orphan cleanup deletes it.
    assert sync_redis.zscore(keys.BLOBS_ORPHAN, sha) is not None
    assert list((storage.root / "tmp").iterdir()) == []
    assert used(sync_redis, owner) == 6


def test_upload_over_quota_of_a_referenced_blob_keeps_it(client, sync_redis, owner, storage):
    sha = hashlib.sha256(b"second").hexdigest()
    with browser_client() as other:
        assert upload(other, b"second").status_code == 201
    assert upload(client, b"first!").status_code == 201

    response = upload(client, b"second")

    assert_refused(response)
    assert sync_redis.hget(keys.blob(sha), "refs") == "1"
    assert sync_redis.zscore(keys.BLOBS_ORPHAN, sha) is None
    assert storage.exists(sha)
    assert list((storage.root / "tmp").iterdir()) == []
    assert used(sync_redis, owner) == 6


def test_chunked_upload_over_quota_after_stream(client, sync_redis, owner, storage):
    def concurrent_upload():
        sync_redis.hset(keys.quota(owner), "bytes", 6)

    response = client.post(
        "/api/v1/files",
        content=multipart_chunks(b"second", between=concurrent_upload),
        headers=MULTIPART,
    )

    assert_refused(response)
    assert sync_redis.keys("file:*") == []
    assert list((storage.root / "tmp").iterdir()) == []
    assert used(sync_redis, owner) == 6


def test_dedup_hit_passes_at_quota(client, sync_redis, owner):
    assert upload(client, b"first!").status_code == 201
    sync_redis.hset(keys.quota(owner), "bytes", QUOTA)

    assert upload(client, b"first!").status_code == 200

    assert used(sync_redis, owner) == QUOTA


def test_dedup_hit_adds_nothing(client, sync_redis, owner):
    assert upload(client, b"first!").status_code == 201
    assert upload(client, b"first!").status_code == 200

    assert used(sync_redis, owner) == 6


def test_delete_frees_quota(client, sync_redis, owner):
    first = upload(client, b"first!").json()
    assert upload(client, b"second").status_code == 413

    assert client.delete(f"/api/v1/files/{first['id']}").status_code == 204

    assert used(sync_redis, owner) == 0
    assert upload(client, b"second").status_code == 201
    assert used(sync_redis, owner) == 6
