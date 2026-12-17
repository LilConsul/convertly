"""The unpack task: a zip batch's entries become uploads, then held items (see `unpack.py`)."""

import asyncio
import hashlib
import io
import os
import zipfile

import fakeredis
import pytest
from PIL import Image

from convertly_core.errors import BatchErrorCode
from convertly_core.infra import keys
from convertly_core.infra.functions import call
from convertly_core.infra.items import entry_file_id
from convertly_core.infra.records import (
    BatchRecord,
    BatchStatus,
    ConversionRecord,
    FileRecord,
    now_ms,
)
from convertly_core.infra.scripts import END_UNPACK, end_unpack_args
from convertly_core.settings import Settings
from convertly_worker import unpack
from core.tests.engine.zips import (
    lying_size_zip,
    make_zip,
    ratio_bomb_zip,
    raw_name_zip,
    symlink_zip,
)

BATCH = "batch1"
OWNER = "owner1"


def run(coro):
    return asyncio.run(coro)


def image(color=(0, 128, 255), fmt="PNG") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), color).save(buffer, fmt)
    return buffer.getvalue()


def add_entries(base: bytes, entries: list[tuple[str, bytes]]) -> bytes:
    """The zip `base` with more entries appended."""
    buffer = io.BytesIO(base)
    with zipfile.ZipFile(buffer, "a", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buffer.getvalue()


class WorkerDied(BaseException):
    pass


@pytest.fixture
def seed_zip(redis, storage):
    """Store an uploaded zip and the ``unpacking`` batch that pins it, as the API does."""

    def factory(data, *, targets=("jpg",), options=None, status=BatchStatus.UNPACKING, fmt="zip"):
        sha = hashlib.sha256(data).hexdigest()
        staged = storage.temp_path()
        staged.write_bytes(data)
        storage.save_file(staged, sha)
        now = now_ms()
        archive = FileRecord(
            id="zip1",
            owner=OWNER,
            name="photos.zip",
            size=len(data),
            format=fmt,
            sha256=sha,
            created_at=now,
            expires_at=now + 60_000,
            kind="upload",
        )
        batch = BatchRecord(
            id=BATCH,
            owner=OWNER,
            status=status,
            created_at=now,
            source_archive="zip1",
            targets=list(targets),
            options=options or {},
        )

        async def write():
            await redis.hset(keys.file("zip1"), mapping=archive.to_hash())
            await redis.hset(keys.blob(sha), mapping={"refs": 1, "size": len(data)})
            await redis.sadd(keys.file_unpacking("zip1"), BATCH)
            await redis.hset(keys.batch(BATCH), mapping=batch.to_hash())
            await redis.sadd(keys.BATCHES_OPEN, BATCH)

        run(write())
        return batch

    return factory


def stored_batch(redis) -> BatchRecord:
    return BatchRecord.from_hash(BATCH, run(redis.hgetall(keys.batch(BATCH))))


def extracted_files(redis) -> list[FileRecord]:
    """Every file taken from the batch's zip, by the derived ids of its first 20 entries."""
    records = []
    for index in range(20):
        file_id = entry_file_id(BATCH, index)
        fields = run(redis.hgetall(keys.file(file_id)))
        if fields:
            records.append(FileRecord.from_hash(file_id, fields))
    return records


def items(redis) -> list[ConversionRecord]:
    ids = run(redis.lrange(keys.batch_items(BATCH), 0, -1))
    return [ConversionRecord.from_hash(i, run(redis.hgetall(keys.conv(i)))) for i in ids]


def conv_keys(redis) -> list[str]:
    return sorted(run(redis.keys("conv:*")))


def quota_bytes(redis) -> int:
    return int(run(redis.hget(keys.quota(OWNER), "bytes")) or 0)


def run_unpack(redis, storage):
    run(unpack.unpack({"batch_id": BATCH}, redis=redis, storage=storage))


def assert_failed(redis, code):
    batch = stored_batch(redis)
    assert batch.status is BatchStatus.FAILED
    assert batch.error is not None
    assert batch.error["code"] == code
    assert run(redis.smembers(keys.file_unpacking("zip1"))) == set()  # the zip's pin is released


def assert_released(redis):
    """No file of the batch is left and the session's quota is given back."""
    assert extracted_files(redis) == []
    assert run(redis.exists(keys.quota(OWNER))) == 0
    assert conv_keys(redis) == []


def test_unpack_creates_files_and_items(redis, storage, seed_zip):
    seed_zip(make_zip([("photos/a.png", image()), ("b.png", image((9, 9, 9)))]))

    run_unpack(redis, storage)

    batch = stored_batch(redis)
    assert batch.status is BatchStatus.IN_PROGRESS
    assert batch.extracted == 2
    assert batch.unpack_errors == []
    files = extracted_files(redis)
    assert [(f.name, f.kind, f.batch, f.format, f.owner) for f in files] == [
        ("photos/a.png", "upload", BATCH, "png", OWNER),
        ("b.png", "upload", BATCH, "png", OWNER),
    ]
    assert quota_bytes(redis) == sum(f.size for f in files)
    created = items(redis)
    assert [(i.source_file, i.target, i.batch) for i in created] == [
        (f.id, "jpg", BATCH) for f in files
    ]
    assert run(redis.sismember(keys.file_pins(files[0].id), created[0].id))  # the source is pinned


def test_unpack_zip_slip_fails_the_batch_and_writes_nothing(redis, storage, seed_zip):
    seed_zip(raw_name_zip(b"../evil.png", image()))

    run_unpack(redis, storage)

    assert_failed(redis, "zip_unsafe")
    assert extracted_files(redis) == []
    assert run(redis.exists(keys.quota(OWNER))) == 0  # nothing was charged
    assert conv_keys(redis) == []


def test_unpack_ratio_bomb_fails_zip_too_large(redis, storage, seed_zip):
    seed_zip(ratio_bomb_zip())

    run_unpack(redis, storage)

    assert_failed(redis, "zip_too_large")
    assert extracted_files(redis) == []


def test_unpack_not_a_zip_fails_invalid_input(redis, storage, seed_zip):
    seed_zip(os.urandom(256))

    run_unpack(redis, storage)  # returns normally: a raised error would be redelivered forever

    assert_failed(redis, "invalid_input")


def test_unpack_symlink_and_unknown_format_go_to_unpack_errors(redis, storage, seed_zip):
    seed_zip(
        add_entries(symlink_zip(), [("a.png", image()), ("notes.bin", b"\x00\x01\x02\x03" * 8)])
    )

    run_unpack(redis, storage)

    batch = stored_batch(redis)
    assert batch.status is BatchStatus.IN_PROGRESS
    assert {e["entry"]: e["code"] for e in batch.unpack_errors} == {
        "link.txt": "skipped",
        "notes.bin": "unknown_format",
    }
    assert [f.name for f in extracted_files(redis)] == ["a.png"]
    assert [i.target for i in items(redis)] == ["jpg"]


def test_unpack_sanitizes_entry_names_and_keeps_folders(redis, storage, seed_zip):
    seed_zip(
        make_zip(
            [
                ("photos/a:b.png", image()),
                ("con.png", image((9, 9, 9))),
                ("dir/c\x01d.png", image((7, 7, 7))),
            ]
        )
    )

    run_unpack(redis, storage)

    assert stored_batch(redis).status is BatchStatus.IN_PROGRESS
    assert [f.name for f in extracted_files(redis)] == ["photos/a_b.png", "_con.png", "dir/cd.png"]


def test_unpack_same_format_pair_is_skipped(redis, storage, seed_zip):
    seed_zip(make_zip([("a.jpg", image(fmt="JPEG")), ("b.png", image())]))

    run_unpack(redis, storage)

    batch = stored_batch(redis)
    jpeg, png = extracted_files(redis)
    assert jpeg.name == "a.jpg"
    assert [(s["file_id"], s["target"], s["code"]) for s in batch.skipped] == [
        (jpeg.id, "jpg", "same_format")
    ]
    assert batch.unpack_errors == []
    assert [i.source_file for i in items(redis)] == [png.id]


def test_unpack_nothing_to_convert_fails_unsupported(redis, storage, seed_zip):
    seed_zip(make_zip([("a.jpg", image(fmt="JPEG"))]))

    run_unpack(redis, storage)

    assert_failed(redis, "unsupported")
    assert items(redis) == []
    assert_released(redis)


def test_unpack_an_option_no_converter_has_fails_invalid_options(redis, storage, seed_zip):
    seed_zip(make_zip([("a.png", image())]), options={"no_such_option": 1})

    run_unpack(redis, storage)

    assert_failed(redis, "invalid_options")
    assert items(redis) == []
    assert_released(redis)


def test_unpack_quota_hit_fails_remaining_entries_only(monkeypatch, redis, storage, seed_zip):
    size = len(image())
    quota = size + size // 2
    monkeypatch.setattr(
        unpack,
        "settings",
        Settings(_env_file=None, session_storage_quota=quota, max_zip_uncompressed_size=10**6),
    )
    seed_zip(make_zip([(f"{n}.png", image((n, n, n))) for n in (1, 2, 3)]))

    run_unpack(redis, storage)

    batch = stored_batch(redis)
    assert [(e["entry"], e["code"]) for e in batch.unpack_errors] == [
        ("2.png", "storage_quota_exceeded"),
        ("3.png", "storage_quota_exceeded"),
    ]
    assert [f.name for f in extracted_files(redis)] == ["1.png"]
    assert len(items(redis)) == 1
    assert quota_bytes(redis) == size


def test_unpack_with_every_entry_over_the_quota_fails_storage_quota_exceeded(
    monkeypatch, redis, storage, seed_zip
):
    monkeypatch.setattr(
        unpack,
        "settings",
        Settings(_env_file=None, session_storage_quota=1, max_zip_uncompressed_size=10**6),
    )
    seed_zip(make_zip([("1.png", image()), ("2.png", image((9, 9, 9)))]))

    run_unpack(redis, storage)

    assert_failed(redis, "storage_quota_exceeded")
    assert_released(redis)


def test_unpack_redelivered_creates_no_duplicates(monkeypatch, redis, storage, seed_zip):
    seed_zip(make_zip([("a.png", image()), ("b.png", image((9, 9, 9)))]))
    real = unpack.extract_entry
    calls = []

    def crash_on_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise WorkerDied
        return real(*args, **kwargs)

    monkeypatch.setattr(unpack, "extract_entry", crash_on_second)
    with pytest.raises(WorkerDied):
        run_unpack(redis, storage)
    assert [f.name for f in extracted_files(redis)] == ["a.png"]
    assert stored_batch(redis).status is BatchStatus.UNPACKING

    run_unpack(redis, storage)

    files = extracted_files(redis)
    assert [f.name for f in files] == ["a.png", "b.png"]
    assert quota_bytes(redis) == sum(f.size for f in files)
    assert len(calls) == 3  # the first entry was not extracted again
    assert [i.source_file for i in items(redis)] == [f.id for f in files]
    assert stored_batch(redis).status is BatchStatus.IN_PROGRESS


def test_unpack_after_cancel_releases_extracted_files(monkeypatch, redis, storage, seed_zip):
    batch = seed_zip(make_zip([("a.png", image()), ("b.png", image((9, 9, 9)))]))
    real = unpack.worker_converters

    async def cancelled_meanwhile(redis_):
        script_keys, argv = end_unpack_args(batch, BatchStatus.CANCELLED, None, now=now_ms())
        await call(redis_, END_UNPACK, script_keys, argv)
        return await real(redis_)

    monkeypatch.setattr(unpack, "worker_converters", cancelled_meanwhile)

    run_unpack(redis, storage)

    assert stored_batch(redis).status is BatchStatus.CANCELLED
    assert extracted_files(redis) == []
    assert conv_keys(redis) == []
    assert run(redis.exists(keys.quota(OWNER))) == 0  # the quota was given back


def test_a_cancel_while_unpacking_stops_taking_entries(monkeypatch, redis, storage, seed_zip):
    batch = seed_zip(make_zip([(f"{n}.png", image((n, n, n))) for n in (1, 2, 3)]))
    real = unpack.detect_format
    staged = []

    def cancel_after_the_first(path):
        staged.append(path)
        if len(staged) == 2:  # the owner cancels while the second entry is extracted
            script_keys, argv = end_unpack_args(batch, BatchStatus.CANCELLED, None, now=now_ms())
            server = redis.connection_pool.connection_kwargs["server"]
            owner = fakeredis.FakeRedis(server=server, decode_responses=True)
            owner.fcall(END_UNPACK.name, len(script_keys), *script_keys, *argv)
        return real(path)

    monkeypatch.setattr(unpack, "detect_format", cancel_after_the_first)

    run_unpack(redis, storage)

    assert len(staged) == 2  # the third entry was never extracted
    assert stored_batch(redis).status is BatchStatus.CANCELLED
    assert_released(redis)  # the entry taken before the cancel gave its quota back


def test_unpack_keeps_the_files_when_a_concurrent_delivery_won_the_batch(
    monkeypatch, redis, storage, seed_zip
):
    seed_zip(make_zip([("a.png", image())]))
    real = unpack.worker_converters

    async def won_by_another_delivery(redis_):
        await redis_.hset(keys.batch(BATCH), "status", BatchStatus.IN_PROGRESS.value)
        return await real(redis_)

    monkeypatch.setattr(unpack, "worker_converters", won_by_another_delivery)

    run_unpack(redis, storage)

    assert stored_batch(redis).status is BatchStatus.IN_PROGRESS
    assert len(extracted_files(redis)) == 1  # the winner lists this file
    assert quota_bytes(redis) > 0


def test_unpack_lying_header_fails_invalid_input_and_releases_the_files(redis, storage, seed_zip):
    seed_zip(lying_size_zip(before=[("a.png", image())]))

    run_unpack(redis, storage)

    assert_failed(redis, "invalid_input")
    assert items(redis) == []
    assert_released(redis)  # the entry taken before the lie gave its quota back


def test_fail_releases_the_files_of_a_batch_cancelled_before(redis, storage, seed_zip):
    batch = seed_zip(make_zip([("a.png", image())]))
    prepared = run(unpack.prepare(redis, storage, BATCH))
    assert prepared is not None
    assert quota_bytes(redis) > 0
    script_keys, argv = end_unpack_args(batch, BatchStatus.CANCELLED, None, now=now_ms())
    run(call(redis, END_UNPACK, script_keys, argv))  # nothing released yet

    run(unpack.fail(redis, batch, BatchErrorCode.INTERNAL_ERROR, "boom"))

    assert stored_batch(redis).status is BatchStatus.CANCELLED  # fail did not overwrite the cancel
    assert_released(redis)


def test_unpack_unexpected_error_fails_the_batch_and_releases_the_files(
    monkeypatch, redis, storage, seed_zip
):
    seed_zip(make_zip([("a.png", image()), ("b.png", image((9, 9, 9)))]))
    real = unpack.detect_format
    calls = []

    def disk_full_on_second(path):
        calls.append(path)
        if len(calls) == 2:
            raise OSError("No space left on device")
        return real(path)

    monkeypatch.setattr(unpack, "detect_format", disk_full_on_second)

    run_unpack(redis, storage)  # returns normally: the worker does not redeliver a raised task

    assert_failed(redis, "internal_error")
    assert len(calls) == 2
    assert_released(redis)


def test_unpack_stops_when_the_disk_gets_too_full(monkeypatch, redis, storage, seed_zip):
    seed_zip(make_zip([("a.png", image()), ("b.png", image((9, 9, 9)))]))
    monkeypatch.setattr(
        unpack,
        "settings",
        Settings(_env_file=None, min_free_space=1_000, max_zip_uncompressed_size=10**6),
    )
    frees = iter([10**9, 1_000])  # room for the first entry, not for the second
    monkeypatch.setattr(storage, "free_space", lambda: next(frees))

    run_unpack(redis, storage)

    assert_failed(redis, "storage_full")
    assert items(redis) == []
    assert_released(redis)  # the first entry gave its quota back


def test_unpack_a_file_gone_before_the_items_fails_and_releases(
    monkeypatch, redis, storage, seed_zip
):
    seed_zip(make_zip([("a.png", image()), ("b.png", image((9, 9, 9)))]))
    real = unpack.worker_converters

    async def expired_meanwhile(redis_):
        await redis_.hset(keys.file(entry_file_id(BATCH, 0)), "expires_at", 1)
        return await real(redis_)

    monkeypatch.setattr(unpack, "worker_converters", expired_meanwhile)

    run_unpack(redis, storage)

    assert_failed(redis, "invalid_input")
    assert_released(redis)


def test_unpack_skips_a_batch_past_unpacking(redis, storage, seed_zip):
    seed_zip(make_zip([("a.png", image())]), status=BatchStatus.IN_PROGRESS)
    before = run(redis.hgetall(keys.batch(BATCH)))

    run_unpack(redis, storage)

    assert run(redis.hgetall(keys.batch(BATCH))) == before
    assert extracted_files(redis) == []
    assert conv_keys(redis) == []


def test_unpack_drops_a_malformed_message(redis, storage):
    run(unpack.unpack({"batch_id": ""}, redis=redis, storage=storage))  # no raise: not redelivered


def seed_earlier_result(redis, data: bytes, *, target="jpg") -> str:
    """A succeeded conversion of `data` to `target` with its result, as a file batch leaves it."""
    from convertly_core import __version__, validate_conversion
    from convertly_core.infra.records import ConversionStatus, reuse_key

    checked = validate_conversion("png", target, {}, check_requirements=False)
    now = now_ms()
    result = FileRecord(
        id="result1",
        owner=OWNER,
        name="a.jpg",
        size=1,
        format="jpeg",
        sha256="0" * 64,
        created_at=now,
        expires_at=now + 60_000,
        kind="result",
    )
    key = reuse_key(
        sha256=hashlib.sha256(data).hexdigest(),
        target=checked.target,
        options={},
        converter=checked.converter,
        version=__version__,
    )
    earlier = ConversionRecord(
        id="earlier1",
        owner=OWNER,
        source_file="upload1",
        source_format="png",
        target=checked.target,
        converter=checked.converter,
        options={},
        status=ConversionStatus.SUCCEEDED,
        queue="fast",
        created_at=now,
        expires_at=now + 60_000,
        reuse_key=key,
        result_file="result1",
    )

    async def write():
        await redis.hset(keys.file("result1"), mapping=result.to_hash())
        await redis.hset(keys.conv("earlier1"), mapping=earlier.to_hash())
        await redis.set(keys.reuse(OWNER, key), "earlier1")

    run(write())
    return "earlier1"


def test_unpack_reuses_an_earlier_result_like_a_file_batch(redis, storage, seed_zip):
    png = image()
    earlier = seed_earlier_result(redis, png)
    seed_zip(make_zip([("a.png", png), ("b.png", image((9, 9, 9)))]))

    run_unpack(redis, storage)

    batch = stored_batch(redis)
    assert batch.status is BatchStatus.IN_PROGRESS
    order = run(redis.lrange(keys.batch_items(BATCH), 0, -1))
    assert order[0] == earlier
    assert len(order) == 2
    assert [i.id for i in items(redis)] == order  # the earlier one is listed, not copied
    assert [i.source_file for i in items(redis)[1:]] == [extracted_files(redis)[1].id]


def test_unpack_a_pair_no_worker_can_run_fails_alone_like_a_file_batch(redis, storage, seed_zip):
    run(redis.hset("worker:w1", mapping={"queue": "fast", "converters": '["image"]'}))
    run(redis.hset("worker:w2", mapping={"queue": "slow", "converters": '["image"]'}))
    seed_zip(make_zip([("a.png", image())]), targets=("jpg", "webp"))

    run_unpack(redis, storage)

    assert stored_batch(redis).status is BatchStatus.IN_PROGRESS
    assert [i.target for i in items(redis)] == ["jpg"]
    [file] = extracted_files(redis)
    batch = stored_batch(redis)
    assert batch.unpack_errors == []
    assert batch.failed == [{"file_id": file.id, "target": "webp", "converter": "webp"}]
