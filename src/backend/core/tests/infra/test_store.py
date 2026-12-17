"""Records loaded from Redis (`reads`), files released and unpacks ended (`store`), `plan_item`'s reuse."""

import asyncio

import fakeredis
import pytest

from convertly_core import __version__
from convertly_core.engine.batch import PairPlan
from convertly_core.infra import keys
from convertly_core.infra.items import Capabilities, entry_file_id, plan_item
from convertly_core.infra.reads import load_batch, load_file, load_files
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    ConversionRecord,
    ConversionStatus,
    FileRecord,
    now_ms,
    reuse_key,
)
from convertly_core.infra.scripts import TAKE_UPLOAD, CreateBatchOutcome, take_upload_args
from convertly_core.infra.store import end_unpacking, release_files, store_batch
from convertly_core.settings import settings

OWNER = "o"
NOW = 1_000
ITEM = PairPlan(target="jpg", converter="image", queue="fast", options={})
KEY = reuse_key(sha256="ab" * 32, target="jpg", options={}, converter="image", version=__version__)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def redis() -> fakeredis.FakeAsyncRedis:
    return fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)


def file(file_id: str = "f1", *, owner: str = OWNER, expires_at: int = 99_999) -> FileRecord:
    return FileRecord(
        id=file_id,
        owner=owner,
        name="a.png",
        size=10,
        format="png",
        sha256="ab" * 32,
        created_at=NOW,
        expires_at=expires_at,
        kind="upload",
    )


def earlier(
    *, owner: str = OWNER, status: ConversionStatus = ConversionStatus.SUCCEEDED
) -> ConversionRecord:
    return ConversionRecord(
        id="c1",
        owner=owner,
        source_file="f1",
        source_format="png",
        target="jpg",
        converter="image",
        options={},
        status=status,
        queue="fast",
        created_at=NOW,
        expires_at=99_999,
        reuse_key=KEY,
        result_file="r1",
    )


def store(redis, *records: FileRecord | ConversionRecord) -> None:
    async def write():
        for record in records:
            key = keys.file(record.id) if isinstance(record, FileRecord) else keys.conv(record.id)
            await redis.hset(key, mapping=record.to_hash())
        await redis.set(keys.reuse(OWNER, KEY), "c1")

    run(write())


def planned(redis, capable=None):
    got = run(
        plan_item(redis, file(), ITEM, owner=OWNER, now=NOW, capable=capable or {}, request_id=None)
    )
    assert got is not None
    return got


def test_load_files_keeps_the_order_and_gives_none_for_a_gone_or_malformed_one(redis):
    store(redis, file("f1"), file("f3"))
    run(redis.hset(keys.file("f2"), mapping={"owner": OWNER}))  # malformed: fields missing

    found = run(load_files(redis, ["f3", "f2", "gone", "f1"]))

    assert [None if f is None else f.id for f in found] == ["f3", None, None, "f1"]
    assert run(load_file(redis, "f1")) == file("f1")
    assert run(load_batch(redis, "gone")) is None


def test_release_files_drops_each_file(redis):
    store(redis, file("f1"))

    run(release_files(redis, [file("f1")], now=NOW))

    assert run(redis.exists(keys.file("f1"))) == 0


def test_plan_item_reuses_the_owners_succeeded_conversion_whose_result_is_there(redis):
    store(redis, earlier(), file("r1"))

    got = planned(redis)

    assert got.reused
    assert got.record == earlier()


@pytest.mark.parametrize(
    "records",
    [
        pytest.param((), id="no-earlier-conversion"),
        pytest.param((earlier(owner="other"), file("r1")), id="another-owners"),
        pytest.param((earlier(status=ConversionStatus.FAILED), file("r1")), id="not-succeeded"),
        pytest.param((earlier(),), id="result-gone"),
        pytest.param((earlier(), file("r1", owner="other")), id="result-another-owners"),
        pytest.param((earlier(), file("r1", expires_at=NOW)), id="result-expired"),
    ],
)
def test_plan_item_builds_a_new_item_when_nothing_can_be_reused(redis, records):
    store(redis, *records)

    got = planned(redis)

    assert not got.reused
    assert got.record.id != "c1"
    assert got.record.reuse_key == KEY


def test_plan_item_is_none_when_no_live_worker_can_run_it(redis):
    capable: Capabilities = {"fast": {"other"}, "slow": set()}

    assert (
        run(plan_item(redis, file(), ITEM, owner=OWNER, now=NOW, capable=capable, request_id=None))
        is None
    )


def test_plan_item_reuses_an_earlier_result_even_with_no_live_worker(redis):
    store(redis, earlier(), file("r1"))

    assert planned(redis, {"fast": set(), "slow": set()}).reused


# Ending a batch expires it a file TTL after now: the clock must be real, the files live past it.
LATER = now_ms() + 10 * settings.file_ttl_seconds * 1000


def unpacking(**changes: object) -> BatchRecord:
    fields: dict[str, object] = {
        "id": "b1",
        "owner": OWNER,
        "status": BatchStatus.UNPACKING,
        "created_at": NOW,
        "source_archive": "zip1",
        "targets": ["jpg"],
    }
    return BatchRecord.model_validate(fields | changes)


def take_entries(redis, batch: BatchRecord, indexes: list[int]) -> None:
    """Take entry files as the unpacking worker does, then forget them (as a dead worker)."""

    async def write():
        await redis.hset(keys.batch(batch.id), mapping=batch.to_hash())
        for index in indexes:
            entry = file(entry_file_id(batch.id, index), expires_at=LATER).model_copy(
                update={"batch": batch.id}
            )
            script_keys, argv = take_upload_args(entry, index=index, quota=10_000)
            await redis.eval(TAKE_UPLOAD, len(script_keys), *script_keys, *argv)

    run(write())


def test_end_unpacking_releases_every_file_taken_even_when_the_caller_never_saw_them(redis):
    stale = unpacking()
    take_entries(redis, stale, [0, 2])

    ended = run(end_unpacking(redis, stale, BatchStatus.CANCELLED, None, now=now_ms()))

    assert ended
    assert run(load_batch(redis, "b1")).status is BatchStatus.CANCELLED
    ids = [entry_file_id("b1", index) for index in range(3)]
    assert run(load_files(redis, ids)) == [None, None, None]
    assert int(run(redis.hget(keys.quota(OWNER), "bytes")) or 0) == 0


def test_end_unpacking_keeps_the_files_of_a_batch_that_went_on(redis):
    take_entries(redis, unpacking(), [0])
    run(redis.hset(keys.batch("b1"), "status", BatchStatus.IN_PROGRESS))

    ended = run(end_unpacking(redis, unpacking(), BatchStatus.FAILED, None, now=now_ms()))

    assert not ended
    assert run(load_file(redis, entry_file_id("b1", 0))) is not None


def stored_zip(redis, *, owner: str = OWNER, expires_at: int = LATER) -> None:
    run(
        redis.hset(
            keys.file("zip1"), mapping=file("zip1", owner=owner, expires_at=expires_at).to_hash()
        )
    )


def test_store_batch_stores_a_zip_batch_unpacking_and_pins_its_zip(redis):
    stored_zip(redis)

    outcome = run(store_batch(redis, unpacking(), [], [], now=NOW, open_limit=2))

    assert outcome is CreateBatchOutcome.CREATED
    assert run(load_batch(redis, "b1")).status is BatchStatus.UNPACKING
    assert run(redis.smembers(keys.file_pins("zip1"))) == {"b1"}
    assert run(redis.smembers(keys.batches_open_owner(OWNER))) == {"b1"}
    assert run(redis.zscore(keys.batches_owner(OWNER), "b1")) == NOW
    assert run(redis.exists(keys.batch_items("b1"))) == 0


@pytest.mark.parametrize("zip_file", [{"owner": "someone else"}, {"expires_at": NOW}, None])
def test_store_batch_refuses_a_zip_that_is_gone(redis, zip_file):
    if zip_file is not None:
        stored_zip(redis, **zip_file)

    outcome = run(store_batch(redis, unpacking(), [], [], now=NOW, open_limit=2))

    assert outcome is CreateBatchOutcome.SOURCE_GONE
    assert run(redis.exists(keys.batch("b1"))) == 0
    assert run(redis.exists(keys.file_pins("zip1"))) == 0


def test_store_batch_counts_a_zip_batch_against_the_open_limit(redis):
    stored_zip(redis)
    run(redis.hset(keys.batch("old"), mapping=unpacking(id="old").to_hash()))
    run(redis.sadd(keys.batches_open_owner(OWNER), "old"))

    outcome = run(store_batch(redis, unpacking(), [], [], now=NOW, open_limit=1))

    assert outcome is CreateBatchOutcome.TOO_MANY_OPEN
    assert run(redis.exists(keys.batch("b1"))) == 0
