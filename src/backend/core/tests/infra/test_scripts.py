import fakeredis
import pytest

from convertly_core.infra import keys
from convertly_core.infra.records import FileRecord
from convertly_core.infra.scripts import (
    RELEASE_FILE,
    TAKE_FILE,
    release_file_args,
    take_file_args,
)

SHA = "a" * 64


def make_file(file_id: str = "f1", owner: str = "o") -> FileRecord:
    return FileRecord(
        id=file_id,
        owner=owner,
        name="cat.png",
        size=10,
        format="png",
        sha256=SHA,
        created_at=1_000,
        expires_at=5_000,
        kind="upload",
    )


@pytest.fixture
def redis() -> fakeredis.FakeRedis:
    return fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)


def take(redis: fakeredis.FakeRedis, record: FileRecord) -> None:
    file_keys, argv = take_file_args(record)
    redis.eval(TAKE_FILE, len(file_keys), *file_keys, *argv)


def release(
    redis: fakeredis.FakeRedis, record: FileRecord, *, owner: str | None = "o", now: int = 9_000
) -> int:
    file_keys, argv = release_file_args(
        record.id, owner=owner, sha256=record.sha256, now=now, file_owner=record.owner
    )
    return int(redis.eval(RELEASE_FILE, len(file_keys), *file_keys, *argv))


def test_take_file_indexes_and_counts_the_blob(redis: fakeredis.FakeRedis) -> None:
    take(redis, make_file())

    assert redis.hget(keys.file("f1"), "name") == "cat.png"
    assert redis.zscore(keys.files_owner("o"), "f1") == 1_000
    assert redis.zscore(keys.FILES_EXPIRY, "f1") == 5_000
    assert redis.hgetall(keys.blob(SHA)) == {"refs": "1", "size": "10", "created_at": "1000"}
    assert redis.zscore(keys.BLOBS_ORPHAN, SHA) is None


def test_take_file_rescues_an_orphan_blob(redis: fakeredis.FakeRedis) -> None:
    redis.zadd(keys.BLOBS_ORPHAN, {SHA: 500})

    take(redis, make_file())

    assert redis.zscore(keys.BLOBS_ORPHAN, SHA) is None


def test_release_file_marks_the_last_reference_orphan(redis: fakeredis.FakeRedis) -> None:
    record = make_file()
    take(redis, record)

    assert release(redis, record) == 1

    assert not redis.exists(keys.file("f1"))
    assert redis.zscore(keys.files_owner("o"), "f1") is None
    assert redis.zscore(keys.FILES_EXPIRY, "f1") is None
    assert redis.hget(keys.blob(SHA), "refs") == "0"
    assert redis.zscore(keys.BLOBS_ORPHAN, SHA) == 9_000


def test_release_file_keeps_a_shared_blob(redis: fakeredis.FakeRedis) -> None:
    first, second = make_file("f1"), make_file("f2")
    take(redis, first)
    take(redis, second)

    assert release(redis, first) == 1

    assert redis.hget(keys.blob(SHA), "refs") == "1"
    assert redis.zscore(keys.BLOBS_ORPHAN, SHA) is None
    assert redis.exists(keys.file("f2"))


def test_release_file_drops_the_dedupe_entry_only_for_its_own_file(
    redis: fakeredis.FakeRedis,
) -> None:
    first, second = make_file("f1"), make_file("f2")
    take(redis, first)
    take(redis, second)
    redis.set(keys.files_hash("o", SHA), "f2")

    release(redis, first)
    assert redis.get(keys.files_hash("o", SHA)) == "f2"

    release(redis, second)
    assert redis.get(keys.files_hash("o", SHA)) is None


def test_release_file_refuses_while_pinned(redis: fakeredis.FakeRedis) -> None:
    record = make_file()
    take(redis, record)
    redis.sadd(keys.file_pins("f1"), "c1")

    assert release(redis, record) == -1

    assert redis.exists(keys.file("f1"))
    assert redis.hget(keys.blob(SHA), "refs") == "1"


def test_release_file_checks_the_owner(redis: fakeredis.FakeRedis) -> None:
    record = make_file()
    take(redis, record)

    assert release(redis, record, owner="other") == 0
    assert redis.exists(keys.file("f1"))

    assert release(redis, record, owner=None) == 1
    assert not redis.exists(keys.file("f1"))


def test_release_file_of_a_missing_file_does_nothing(redis: fakeredis.FakeRedis) -> None:
    assert release(redis, make_file(), owner=None) == 0
    assert not redis.exists(keys.blob(SHA))
