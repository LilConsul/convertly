import asyncio
import hashlib
import logging
import os
import time

import pytest

from convertly_core.infra import keys
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    ConversionRecord,
    ConversionStatus,
    FileRecord,
)
from convertly_core.infra.scripts import CLAIM_ORPHAN, TAKE_FILE, take_file_args
from convertly_core.infra.storage import LocalStorage
from convertly_core.settings import settings
from convertly_scheduler.cleanup import (
    delete_orphan_blobs,
    reconcile,
    remove_dead_work_dirs,
    sweep_expired_files,
)

NOW = 1_800_000_000_000  # epoch ms
GRACE_MS = int(settings.blob_grace_seconds * 1000)
DATA = b"hello"
SHA = hashlib.sha256(DATA).hexdigest()


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path / "store")


def age(path, *, ms_before_now):
    """Set `path`'s mtime to `ms_before_now` milliseconds before NOW."""
    seconds = (NOW - ms_before_now) / 1000
    os.utime(path, (seconds, seconds))


def store_blob(storage, data=DATA):
    staged = storage.temp_path()
    staged.write_bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    storage.save_file(staged, sha)
    return sha


async def take(redis, file_id="f1", *, owner="o", sha=SHA, expires_at=NOW - 1):
    record = FileRecord(
        id=file_id,
        owner=owner,
        name="cat.png",
        size=len(DATA),
        format="png",
        sha256=sha,
        created_at=1_000,
        expires_at=expires_at,
        kind="upload",
    )
    file_keys, argv = take_file_args(record)
    await redis.eval(TAKE_FILE, len(file_keys), *file_keys, *argv)
    return record


async def add_conv(redis, conv_id="c1", *, status=ConversionStatus.NOT_STARTED, worker=None):
    conv = ConversionRecord(
        id=conv_id,
        owner="o",
        source_file="f1",
        source_format="png",
        target="jpg",
        converter="image",
        status=status,
        queue="fast",
        created_at=1_000,
        expires_at=NOW + 10_000_000,
        worker=worker,
    )
    await redis.hset(keys.conv(conv_id), mapping=conv.to_hash())


async def pin(redis, conv_id="c1", file_id="f1"):
    await redis.sadd(keys.file_pins(file_id), conv_id)


def test_expired_unpinned_file_is_released(redis):
    async def scenario():
        await take(redis)
        released = await sweep_expired_files(redis, now=NOW)
        return (
            released,
            await redis.exists(keys.file("f1")),
            await redis.zscore(keys.FILES_EXPIRY, "f1"),
            await redis.zscore(keys.BLOBS_ORPHAN, SHA),
        )

    assert asyncio.run(scenario()) == (1, 0, None, NOW)


def test_unexpired_file_is_kept(redis):
    async def scenario():
        await take(redis, expires_at=NOW + 1)
        return await sweep_expired_files(redis, now=NOW), await redis.exists(keys.file("f1"))

    assert asyncio.run(scenario()) == (0, 1)


def test_pinned_expired_file_waits_for_its_conversion(redis):
    async def scenario():
        await take(redis)
        await add_conv(redis)
        await pin(redis)
        first = await sweep_expired_files(redis, now=NOW)
        kept = await redis.exists(keys.file("f1"))
        await redis.hset(keys.conv("c1"), "status", ConversionStatus.SUCCEEDED)
        second = await sweep_expired_files(redis, now=NOW + 1)
        return first, kept, second, await redis.exists(keys.file("f1"))

    assert asyncio.run(scenario()) == (0, 1, 1, 0)


def test_zip_stays_while_its_batch_unpacks(redis):
    async def scenario():
        await take(redis)
        batch = BatchRecord(
            id="b1",
            owner="o",
            status=BatchStatus.UNPACKING,
            created_at=1_000,
            source_archive="f1",
        )
        await redis.hset(keys.batch("b1"), mapping=batch.to_hash())
        await pin(redis, "b1")
        first = await sweep_expired_files(redis, now=NOW)
        kept = await redis.exists(keys.file("f1")), await redis.smembers(keys.file_pins("f1"))
        await redis.hset(keys.batch("b1"), "status", BatchStatus.IN_PROGRESS)
        second = await sweep_expired_files(redis, now=NOW + 1)
        return first, kept, second, await redis.exists(keys.file("f1"))

    assert asyncio.run(scenario()) == (0, (1, {"b1"}), 1, 0)


def test_running_conversion_keeps_its_pin(redis):
    async def scenario():
        await take(redis)
        await add_conv(redis, status=ConversionStatus.IN_PROGRESS, worker="w1")
        await pin(redis)
        released = await sweep_expired_files(redis, now=NOW)
        return released, await redis.smembers(keys.file_pins("f1"))

    assert asyncio.run(scenario()) == (0, {"c1"})


def test_stale_pin_is_dropped(redis):
    async def scenario():
        await take(redis)
        await add_conv(redis, "done", status=ConversionStatus.FAILED)
        await pin(redis, "done")
        await pin(redis, "gone")
        released = await sweep_expired_files(redis, now=NOW)
        return released, await redis.exists(keys.file_pins("f1"), keys.file("f1"))

    assert asyncio.run(scenario()) == (1, 0)


def test_expiry_entry_without_a_record_is_dropped(redis):
    async def scenario():
        await redis.zadd(keys.FILES_EXPIRY, {"ghost": 1})
        released = await sweep_expired_files(redis, now=NOW)
        return released, await redis.zscore(keys.FILES_EXPIRY, "ghost")

    assert asyncio.run(scenario()) == (0, None)


def test_sweep_looks_past_a_full_batch_of_pinned_files(redis):
    async def scenario():
        await add_conv(redis)
        for file_id in ("a", "b"):
            await take(redis, file_id, expires_at=NOW - 10)
            await pin(redis, "c1", file_id)
        await take(redis, "c", expires_at=NOW - 5)
        released = await sweep_expired_files(redis, now=NOW, batch=1)
        return released, await redis.exists(keys.file("c"))

    assert asyncio.run(scenario()) == (1, 0)


def test_orphan_blob_is_deleted_after_the_grace(redis, storage):
    async def scenario():
        store_blob(storage)
        await take(redis)
        await sweep_expired_files(redis, now=NOW)
        early = await delete_orphan_blobs(redis, storage, now=NOW + GRACE_MS - 1)
        still_there = storage.exists(SHA)
        late = await delete_orphan_blobs(redis, storage, now=NOW + GRACE_MS)
        return early, still_there, late, storage.exists(SHA), await redis.exists(keys.blob(SHA))

    assert asyncio.run(scenario()) == (0, True, 1, False, 0)


def test_reused_orphan_is_not_deleted(redis, storage):
    async def scenario():
        store_blob(storage)
        await take(redis)
        await sweep_expired_files(redis, now=NOW)
        await take(redis, "f2", expires_at=NOW + 10_000_000)
        deleted = await delete_orphan_blobs(redis, storage, now=NOW + GRACE_MS)
        return (
            deleted,
            storage.exists(SHA),
            await redis.hget(keys.blob(SHA), "refs"),
            await redis.zscore(keys.BLOBS_ORPHAN, SHA),
        )

    assert asyncio.run(scenario()) == (0, True, "1", None)


def test_blob_taken_between_claim_and_delete_is_kept(redis, storage, monkeypatch, caplog):
    real_eval = redis.eval

    async def upload_right_after_the_claim(script, *args):
        claimed = await real_eval(script, *args)
        if script == CLAIM_ORPHAN and claimed:
            await take(redis, "f2", expires_at=NOW + 10_000_000)  # its re-check already passed
        return claimed

    async def scenario():
        store_blob(storage)
        await take(redis)
        await sweep_expired_files(redis, now=NOW)
        monkeypatch.setattr(redis, "eval", upload_right_after_the_claim)
        deleted = await delete_orphan_blobs(redis, storage, now=NOW + GRACE_MS)
        return deleted, storage.exists(SHA), await redis.hget(keys.blob(SHA), "refs")

    with caplog.at_level(logging.WARNING, logger="convertly_scheduler"):
        assert asyncio.run(scenario()) == (0, True, "1")
    assert storage.path(SHA).read_bytes() == DATA
    assert list((storage.root / "tmp").iterdir()) == []
    assert "taken again" in caplog.text


def test_temp_sweep_during_a_delete_keeps_a_blob_taken_again(redis, storage, monkeypatch):
    real_eval, real_detach = redis.eval, storage.detach

    async def upload_right_after_the_claim(script, *args):
        claimed = await real_eval(script, *args)
        if script == CLAIM_ORPHAN and claimed:
            await take(redis, "f2", expires_at=NOW + 10_000_000)
        return claimed

    def reconcile_sweeps_tmp_right_after(sha256):
        detached = real_detach(sha256)
        cutoff = time.time() - settings.blob_grace_seconds  # a reconcile running right now
        for stale in list(storage.stale_temp_files(cutoff)):
            stale.unlink()
        return detached

    async def scenario():
        store_blob(storage)
        os.utime(storage.path(SHA), (1_000, 1_000))  # stored long ago
        await take(redis)
        await sweep_expired_files(redis, now=NOW)
        monkeypatch.setattr(redis, "eval", upload_right_after_the_claim)
        monkeypatch.setattr(storage, "detach", reconcile_sweeps_tmp_right_after)
        deleted = await delete_orphan_blobs(redis, storage, now=NOW + GRACE_MS)
        return deleted, storage.exists(SHA)

    assert asyncio.run(scenario()) == (0, True)
    assert storage.path(SHA).read_bytes() == DATA


def test_shared_blob_survives_one_release(redis, storage):
    async def scenario():
        store_blob(storage)
        await take(redis, "f1", owner="a")
        await take(redis, "f2", owner="b", expires_at=NOW + 10_000_000)
        released = await sweep_expired_files(redis, now=NOW)
        deleted = await delete_orphan_blobs(redis, storage, now=NOW + GRACE_MS)
        return released, deleted, storage.exists(SHA), await redis.hget(keys.blob(SHA), "refs")

    assert asyncio.run(scenario()) == (1, 0, True, "1")


def test_reconcile_deletes_unknown_blobs(redis, storage):
    async def scenario():
        old = store_blob(storage)
        fresh = store_blob(storage, b"fresh")
        known = store_blob(storage, b"known")
        for sha in (old, known):
            age(storage.path(sha), ms_before_now=GRACE_MS + 1)
        age(storage.path(fresh), ms_before_now=GRACE_MS - 1)
        await redis.hset(keys.blob(known), mapping={"refs": 1, "size": 5})
        deleted = await reconcile(redis, storage, now=NOW)
        return deleted, storage.exists(old), storage.exists(fresh), storage.exists(known)

    assert asyncio.run(scenario()) == (1, False, True, True)


def test_reconcile_requeues_a_leaked_zero_ref_blob(redis, storage):
    async def scenario():
        await redis.hset(keys.blob(SHA), mapping={"refs": 0, "size": 5})
        await redis.hset(keys.blob("b" * 64), mapping={"refs": 1, "size": 5})
        await redis.zadd(keys.BLOBS_ORPHAN, {"c" * 64: 7})
        await redis.hset(keys.blob("c" * 64), mapping={"refs": 0, "size": 5})
        await reconcile(redis, storage, now=NOW)
        return await redis.zrange(keys.BLOBS_ORPHAN, 0, -1, withscores=True)

    assert asyncio.run(scenario()) == [("c" * 64, 7), (SHA, NOW)]


def test_reconcile_deletes_stale_temp_files(redis, storage):
    async def scenario():
        old, fresh = storage.temp_path(), storage.temp_path()
        old.write_bytes(b"x")
        fresh.write_bytes(b"x")
        age(old, ms_before_now=GRACE_MS + 1)
        age(fresh, ms_before_now=0)
        deleted = await reconcile(redis, storage, now=NOW)
        return deleted, old.exists(), fresh.exists()

    assert asyncio.run(scenario()) == (1, False, True)


def test_dead_work_dir_is_removed(redis, storage):
    async def scenario():
        await add_conv(redis, "dead", status=ConversionStatus.IN_PROGRESS, worker="gone")
        dirs = [storage.work_dir(name) for name in ("dead", "finished", "unknown")]
        await add_conv(redis, "finished", status=ConversionStatus.SUCCEEDED)
        for work in dirs:
            age(work, ms_before_now=GRACE_MS + 1)
        removed = await remove_dead_work_dirs(redis, storage, now=NOW)
        return removed, [work.exists() for work in dirs]

    assert asyncio.run(scenario()) == (3, [False, False, False])


def test_live_work_dir_is_kept(redis, storage):
    async def scenario():
        await add_conv(redis, "live", status=ConversionStatus.IN_PROGRESS, worker="w1")
        await redis.hset(keys.worker("w1"), mapping={"queue": "fast", "concurrency": 1})
        live = storage.work_dir("live")
        fresh = storage.work_dir("fresh")
        age(live, ms_before_now=GRACE_MS + 1)
        age(fresh, ms_before_now=0)
        removed = await remove_dead_work_dirs(redis, storage, now=NOW)
        return removed, live.exists(), fresh.exists()

    assert asyncio.run(scenario()) == (0, True, True)
