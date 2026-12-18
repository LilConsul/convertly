import fakeredis
import pytest

from convertly_core.infra import keys
from convertly_core.infra.batches import final_status, summarize, summarize_batch
from convertly_core.infra.functions import LIBRARY
from convertly_core.infra.functions.batches import RELEASE_HELD, release_held_args
from convertly_core.infra.functions.common import flatten
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    BatchSummary,
    ConversionRecord,
    ConversionStatus,
    ProgressStage,
)


def make_conv(conv_id: str = "c1", **changes: object) -> ConversionRecord:
    fields: dict[str, object] = {
        "id": conv_id,
        "owner": "o",
        "source_file": "src",
        "source_format": "png",
        "target": "jpg",
        "converter": "image",
        "status": ConversionStatus.NOT_STARTED,
        "queue": "fast",
        "created_at": 1_000,
        "expires_at": 99_999_999_999_999,
    }
    return ConversionRecord.model_validate(fields | changes)


def held(conv_id: str) -> ConversionRecord:
    return make_conv(conv_id, stage=ProgressStage.HELD, batch="b1")


def test_summarize_counts_and_percent() -> None:
    items = [
        held("h"),
        make_conv("q", stage=ProgressStage.QUEUED),
        make_conv("r", status=ConversionStatus.IN_PROGRESS, percent=40),
        make_conv("s", status=ConversionStatus.SUCCEEDED, percent=100),
        make_conv("f", status=ConversionStatus.FAILED, percent=10),
        None,
    ]
    summary = summarize(items)
    counts = (
        summary.total,
        summary.held,
        summary.queued,
        summary.running,
        summary.succeeded,
        summary.failed,
        summary.cancelled,
    )
    assert counts == (6, 1, 1, 1, 1, 2, 0)
    assert summary.percent == round((0 + 0 + 40 + 100 + 100 + 100) / 6)


def test_summarize_of_nothing() -> None:
    assert summarize([]) == BatchSummary(
        total=0, held=0, queued=0, running=0, succeeded=0, failed=0, cancelled=0, percent=0
    )


def _summary(**counts: int) -> BatchSummary:
    base = dict.fromkeys(("held", "queued", "running", "succeeded", "failed", "cancelled"), 0)
    base |= counts
    return BatchSummary(total=sum(base.values()), percent=0, **base)


@pytest.mark.parametrize(
    ("counts", "status"),
    [
        ({"succeeded": 2}, BatchStatus.SUCCEEDED),
        ({"succeeded": 1, "cancelled": 1}, BatchStatus.PARTIALLY_SUCCEEDED),
        ({"succeeded": 1, "failed": 1}, BatchStatus.PARTIALLY_SUCCEEDED),
        ({"failed": 1, "cancelled": 1}, BatchStatus.FAILED),
        ({"cancelled": 2}, BatchStatus.CANCELLED),
        ({"succeeded": 1, "held": 1}, None),
        ({"succeeded": 1, "queued": 1}, None),
        ({"succeeded": 1, "running": 1}, None),
    ],
)
def test_final_status(counts: dict[str, int], status: BatchStatus | None) -> None:
    assert final_status(_summary(**counts)) is status


@pytest.fixture
def redis() -> fakeredis.FakeRedis:
    """A fresh Redis with the shared library loaded."""
    client = fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)
    client.function_load(LIBRARY.text)
    return client


def store(redis: fakeredis.FakeRedis, conv: ConversionRecord) -> None:
    redis.hset(keys.conv(conv.id), items=flatten(conv.to_hash()))


def hold(redis: fakeredis.FakeRedis, *convs: ConversionRecord) -> None:
    for conv in convs:
        store(redis, conv)
        redis.rpush(keys.batch_held("b1"), conv.id)


def hash_of(redis: fakeredis.FakeRedis, conv_id: str) -> dict[str, str]:
    return {str(field): str(value) for field, value in redis.hgetall(keys.conv(conv_id)).items()}


NOW = 5_000


def release(redis: fakeredis.FakeRedis, *, limit: int) -> int:
    head = [str(conv_id) for conv_id in redis.lrange(keys.batch_held("b1"), 0, limit - 1)]
    records = {
        conv_id: ConversionRecord.from_hash(conv_id, hash_of(redis, conv_id))
        for conv_id in head
        if redis.exists(keys.conv(conv_id))
    }
    members = sorted(str(member) for member in redis.smembers(keys.convs_active("o")))
    script_keys, argv = release_held_args("o", "b1", head, records, members, limit=limit, now=NOW)
    return int(redis.fcall(RELEASE_HELD.name, len(script_keys), *script_keys, *argv))


def stage(redis: fakeredis.FakeRedis, conv_id: str) -> str | None:
    value = redis.hget(keys.conv(conv_id), "stage")
    return None if value is None else str(value)


def test_release_fills_only_free_slots_in_order(redis: fakeredis.FakeRedis) -> None:
    store(redis, make_conv("single", stage=ProgressStage.QUEUED))
    redis.sadd(keys.convs_active("o"), "single")
    hold(redis, held("a"), held("b"), held("c"))
    assert release(redis, limit=2) == 1
    assert stage(redis, "a") == "queued"
    assert stage(redis, "b") == "held"
    assert redis.lrange(keys.batch_held("b1"), 0, -1) == ["b", "c"]
    assert redis.smembers(keys.convs_active("o")) == {"single", "a"}
    assert redis.lrange(keys.pending("fast", "o"), 0, -1) == ["a"]
    assert redis.lrange(keys.pending_sessions("fast"), 0, -1) == ["o"]


def test_release_stamps_the_item_and_the_batch(redis: fakeredis.FakeRedis) -> None:
    hold(redis, held("a"), held("b"))
    release(redis, limit=1)
    assert hash_of(redis, "a")["queued_at"] == str(NOW)
    assert "queued_at" not in hash_of(redis, "b")
    assert redis.hget(keys.batch("b1"), "released_at") == str(NOW)


def test_a_release_of_nothing_leaves_the_batch_alone(redis: fakeredis.FakeRedis) -> None:
    redis.sadd(keys.convs_active("o"), "busy")
    store(redis, make_conv("busy", stage=ProgressStage.QUEUED))
    hold(redis, held("a"))
    assert release(redis, limit=1) == 0
    assert redis.hget(keys.batch("b1"), "released_at") is None


def test_release_drops_stale_active_members(redis: fakeredis.FakeRedis) -> None:
    store(redis, make_conv("done", status=ConversionStatus.SUCCEEDED))
    redis.sadd(keys.convs_active("o"), "done")
    hold(redis, held("a"))
    assert release(redis, limit=1) == 1
    assert redis.smembers(keys.convs_active("o")) == {"a"}


def test_release_skips_finished_and_gone_candidates(redis: fakeredis.FakeRedis) -> None:
    hold(redis, make_conv("x", status=ConversionStatus.CANCELLED, batch="b1"), held("a"))
    redis.rpush(keys.batch_held("b1"), "gone")
    hold(redis, held("b"))
    assert release(redis, limit=3) == 1
    assert stage(redis, "a") == "queued"
    assert redis.lrange(keys.batch_held("b1"), 0, -1) == ["b"]


def test_a_gone_item_at_the_head_is_popped(redis: fakeredis.FakeRedis) -> None:
    redis.rpush(keys.batch_held("b1"), "gone")
    hold(redis, held("a"))
    assert release(redis, limit=2) == 1
    assert redis.lrange(keys.batch_held("b1"), 0, -1) == []


def test_release_never_doubles_an_item(redis: fakeredis.FakeRedis) -> None:
    hold(redis, held("a"), held("b"))
    records = {"a": ConversionRecord.from_hash("a", hash_of(redis, "a"))}
    script_keys, argv = release_held_args("o", "b1", ["a"], records, [], limit=5, now=NOW)
    assert int(redis.fcall(RELEASE_HELD.name, len(script_keys), *script_keys, *argv)) == 1
    # The same stale candidate again: "a" is no longer the head, so nothing more is released.
    assert int(redis.fcall(RELEASE_HELD.name, len(script_keys), *script_keys, *argv)) == 0
    assert redis.lrange(keys.pending("fast", "o"), 0, -1) == ["a"]


def test_release_emits_queued_with_the_batch_id(redis: fakeredis.FakeRedis) -> None:
    hold(redis, held("a"))
    release(redis, limit=1)
    for stream in (keys.conv_events("a"), keys.session_events("o")):
        [(_, fields)] = redis.xrange(stream) or []
        assert dict(fields or {}) == {
            "event": "progress",
            "conversion_id": "a",
            "stage": "queued",
            "batch_id": "b1",
        }


def test_skipped_pairs_count_as_done_not_failed() -> None:
    summary = summarize([make_conv("s", status=ConversionStatus.SUCCEEDED)], skipped=1)
    assert (summary.total, summary.succeeded, summary.skipped, summary.percent) == (2, 1, 1, 100)
    assert final_status(summary) is BatchStatus.SUCCEEDED


def test_failed_pairs_count_as_failed() -> None:
    summary = summarize([make_conv("s", status=ConversionStatus.SUCCEEDED)], failed=1)
    assert (summary.total, summary.succeeded, summary.failed, summary.percent) == (2, 1, 1, 100)
    assert final_status(summary) is BatchStatus.PARTIALLY_SUCCEEDED


def test_skipped_pairs_with_a_failure_is_failed() -> None:
    summary = summarize([make_conv("f", status=ConversionStatus.FAILED)], skipped=2)
    assert final_status(summary) is BatchStatus.FAILED


def test_a_zip_entry_lost_to_the_quota_counts_as_failed() -> None:
    batch = BatchRecord(
        id="b1",
        owner="o",
        status=BatchStatus.IN_PROGRESS,
        created_at=1_000,
        source_archive="zip1",
        unpack_errors=[
            {"entry": "big.png", "code": "storage_quota_exceeded", "message": "no room"},
            {"entry": "notes.txt", "code": "unknown_format", "message": "unknown"},
            {"entry": "link", "code": "skipped", "message": "a symbolic link"},
        ],
    )

    summary = summarize_batch(batch, [make_conv("s", status=ConversionStatus.SUCCEEDED)])

    assert (summary.total, summary.succeeded, summary.failed, summary.skipped) == (4, 1, 1, 2)
    assert final_status(summary) is BatchStatus.PARTIALLY_SUCCEEDED
