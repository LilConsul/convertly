import fakeredis
import pytest

from convertly_core.infra import keys
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.functions.files import CREATE_UPLOAD, create_upload_args
from convertly_core.infra.records import FileRecord
from convertly_scheduler.functions import (
    ADVANCE,
    CLAIM_ORPHAN,
    advance_args,
    claim_orphan_args,
)

SHA = "a" * 64


@pytest.fixture
def redis() -> fakeredis.FakeRedis:
    """A fresh Redis with the library loaded."""
    client = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
    client.function_load(LIBRARY.text)
    return client


def make_file() -> FileRecord:
    return FileRecord(
        id="f1",
        owner="o",
        name="cat.png",
        size=10,
        format="png",
        sha256=SHA,
        created_at=1_000,
        expires_at=5_000,
        kind="upload",
    )


def take(redis: fakeredis.FakeRedis, record: FileRecord) -> None:
    file_keys, argv = create_upload_args(record, quota=10**12)
    redis.fcall(CREATE_UPLOAD.name, len(file_keys), *file_keys, *argv)


def advance(redis: fakeredis.FakeRedis, owner: str, conv_id: str | None) -> int:
    script_keys, argv = advance_args("fast", owner, conv_id)
    return int(redis.fcall(ADVANCE.name, len(script_keys), *script_keys, *argv))


def test_advance_pops_the_head_and_rotates_the_session(redis: fakeredis.FakeRedis) -> None:
    redis.rpush(keys.pending("fast", "a"), "a1", "a2")
    redis.rpush(keys.pending_sessions("fast"), "a", "b")

    assert advance(redis, "a", "a1") == 1

    assert redis.lrange(keys.pending("fast", "a"), 0, -1) == ["a2"]
    assert redis.lrange(keys.pending_sessions("fast"), 0, -1) == ["b", "a"]


def test_advance_keeps_a_head_that_changed(redis: fakeredis.FakeRedis) -> None:
    # A retry went to the front between the peek and the advance: it must not be dropped.
    redis.rpush(keys.pending("fast", "a"), "retry", "a1")
    redis.rpush(keys.pending_sessions("fast"), "a", "b")

    advance(redis, "a", "a1")

    assert redis.lrange(keys.pending("fast", "a"), 0, -1) == ["retry", "a1"]
    assert redis.lrange(keys.pending_sessions("fast"), 0, -1) == ["b", "a"]


def test_advance_drops_a_session_with_nothing_left(redis: fakeredis.FakeRedis) -> None:
    redis.rpush(keys.pending("fast", "a"), "a1")
    redis.rpush(keys.pending_sessions("fast"), "a", "b")

    advance(redis, "a", "a1")
    assert redis.lrange(keys.pending_sessions("fast"), 0, -1) == ["b"]

    advance(redis, "b", None)  # b's list was already empty
    assert not redis.exists(keys.pending_sessions("fast"))


def claim(redis: fakeredis.FakeRedis, *, older_than: int | None = 1_000) -> int:
    script_keys, argv = claim_orphan_args(SHA, older_than=older_than)
    return int(redis.fcall(CLAIM_ORPHAN.name, len(script_keys), *script_keys, *argv))


def test_claim_orphan_takes_a_blob_orphaned_before_the_cutoff(redis: fakeredis.FakeRedis) -> None:
    redis.hset(keys.blob(SHA), mapping={"refs": 0, "size": 10})
    redis.zadd(keys.BLOBS_ORPHAN, {SHA: 900})

    assert claim(redis) == 1

    assert not redis.exists(keys.blob(SHA))
    assert redis.zscore(keys.BLOBS_ORPHAN, SHA) is None


def test_claim_orphan_waits_for_the_grace(redis: fakeredis.FakeRedis) -> None:
    redis.hset(keys.blob(SHA), mapping={"refs": 0, "size": 10})
    redis.zadd(keys.BLOBS_ORPHAN, {SHA: 1_100})

    assert claim(redis) == 0

    assert redis.exists(keys.blob(SHA))
    assert redis.zscore(keys.BLOBS_ORPHAN, SHA) == 1_100


def test_claim_orphan_leaves_a_blob_in_use(redis: fakeredis.FakeRedis) -> None:
    redis.hset(keys.blob(SHA), mapping={"refs": 1, "size": 10})
    redis.zadd(keys.BLOBS_ORPHAN, {SHA: 900})

    assert claim(redis) == 0

    assert redis.hget(keys.blob(SHA), "refs") == "1"
    assert redis.zscore(keys.BLOBS_ORPHAN, SHA) is None


def test_claim_orphan_leaves_a_rescued_blob(redis: fakeredis.FakeRedis) -> None:
    redis.zadd(keys.BLOBS_ORPHAN, {SHA: 900})
    take(redis, make_file())

    assert claim(redis) == 0

    assert redis.hget(keys.blob(SHA), "refs") == "1"


def test_claim_orphan_without_a_cutoff_takes_only_an_unknown_blob(
    redis: fakeredis.FakeRedis,
) -> None:
    assert claim(redis, older_than=None) == 1

    redis.hset(keys.blob(SHA), mapping={"refs": 0, "size": 10})
    assert claim(redis, older_than=None) == 0
    assert redis.exists(keys.blob(SHA))
