"""The unpack task: a zip batch's entries become uploads, then held items (see `unpack.py`)."""

import asyncio
import hashlib
import io
import os
import zipfile

import pytest
from PIL import Image

from convertly_core.infra import keys
from convertly_core.infra.items import entry_file_id
from convertly_core.infra.records import BatchRecord, BatchStatus, FileRecord, now_ms
from convertly_core.settings import Settings
from convertly_worker import unpack
from worker.tests.zips import make_zip, ratio_bomb_zip, raw_name_zip

BATCH = "batch1"
OWNER = "owner1"


def run(coro):
    return asyncio.run(coro)


def png(color=(0, 128, 255)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), color).save(buffer, "PNG")
    return buffer.getvalue()


def zip_with_symlink(entries: list[tuple[str, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
        link = zipfile.ZipInfo("link.txt")
        link.create_system = 3  # UNIX
        link.external_attr = 0o120777 << 16  # S_IFLNK
        zf.writestr(link, "target.txt")
    return buffer.getvalue()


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
            await redis.sadd(keys.file_pins("zip1"), BATCH)
            await redis.hset(keys.batch(BATCH), mapping=batch.to_hash())
            await redis.sadd(keys.BATCHES_OPEN, BATCH)

        run(write())
        return batch

    return factory


def stored_batch(redis) -> BatchRecord:
    return BatchRecord.from_hash(BATCH, run(redis.hgetall(keys.batch(BATCH))))


def extracted_files(redis) -> list[FileRecord]:
    """Every file of the batch's zip, by the derived ids of its first 20 entries."""
    records = []
    for index in range(20):
        file_id = entry_file_id(BATCH, index)
        fields = run(redis.hgetall(keys.file(file_id)))
        if fields:
            records.append(FileRecord.from_hash(file_id, fields))
    return records


def prepare(redis, storage):
    return run(unpack.prepare(redis, storage, BATCH))


def assert_failed(redis, code):
    batch = stored_batch(redis)
    assert batch.status is BatchStatus.FAILED
    assert batch.error is not None
    assert batch.error["code"] == code
    assert run(redis.smembers(keys.file_pins("zip1"))) == set()  # the zip's pin is released


def test_zip_slip_fails_the_batch_and_writes_nothing(redis, storage, seed_zip):
    seed_zip(raw_name_zip(b"../evil.png", png()))

    assert prepare(redis, storage) is None

    assert_failed(redis, "zip_unsafe")
    assert extracted_files(redis) == []
    assert run(redis.exists(keys.quota(OWNER))) == 0  # nothing was charged


def test_ratio_bomb_fails_zip_too_large(redis, storage, seed_zip):
    seed_zip(ratio_bomb_zip())

    assert prepare(redis, storage) is None

    assert_failed(redis, "zip_too_large")
    assert extracted_files(redis) == []


def test_not_a_zip_fails_invalid_input_and_returns_normally(redis, storage, seed_zip):
    seed_zip(os.urandom(256))

    assert prepare(redis, storage) is None

    assert_failed(redis, "invalid_input")


def test_symlink_and_unknown_format_go_to_unpack_errors(redis, storage, seed_zip):
    seed_zip(zip_with_symlink([("a.png", png()), ("notes.bin", b"\x00\x01\x02\x03" * 8)]))

    prepared = prepare(redis, storage)

    assert prepared is not None
    assert [f.name for f in prepared.extraction.files] == ["a.png"]
    codes = {e["entry"]: e["code"] for e in prepared.extraction.errors}
    assert codes == {"link.txt": "skipped", "notes.bin": "unknown_format"}
    assert [f.name for f in extracted_files(redis)] == ["a.png"]  # the unknown one left no file


def test_extracted_entries_are_uploads_of_the_batch(redis, storage, seed_zip):
    seed_zip(make_zip([("photos/a.png", png()), ("b.png", png((9, 9, 9)))]))

    prepared = prepare(redis, storage)

    assert prepared is not None
    files = extracted_files(redis)
    assert [(f.name, f.kind, f.batch, f.format, f.owner) for f in files] == [
        ("photos/a.png", "upload", BATCH, "png", OWNER),
        ("b.png", "upload", BATCH, "png", OWNER),
    ]
    assert prepared.extraction.files == files
    assert prepared.extraction.extracted == 2
    assert int(run(redis.hget(keys.quota(OWNER), "bytes"))) == sum(f.size for f in files)


def test_quota_hit_fails_remaining_entries_only(monkeypatch, redis, storage, seed_zip):
    size = len(png())
    monkeypatch.setattr(
        unpack,
        "settings",
        Settings(
            _env_file=None, session_storage_quota=size + size // 2, max_zip_uncompressed_size=10**6
        ),
    )
    seed_zip(make_zip([(f"{n}.png", png((n, n, n))) for n in (1, 2, 3)]))

    prepared = prepare(redis, storage)

    assert prepared is not None
    assert [f.name for f in prepared.extraction.files] == ["1.png"]
    assert [(e["entry"], e["code"]) for e in prepared.extraction.errors] == [
        ("2.png", "storage_quota_exceeded"),
        ("3.png", "storage_quota_exceeded"),
    ]
    assert [f.name for f in extracted_files(redis)] == ["1.png"]
    assert int(run(redis.hget(keys.quota(OWNER), "bytes"))) == size


def test_redelivered_creates_no_duplicates(monkeypatch, redis, storage, seed_zip):
    seed_zip(make_zip([("a.png", png()), ("b.png", png((9, 9, 9)))]))
    real = unpack.extract_entry
    calls = []

    def crash_on_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("the worker died")
        return real(*args, **kwargs)

    monkeypatch.setattr(unpack, "extract_entry", crash_on_second)
    with pytest.raises(RuntimeError, match="the worker died"):
        prepare(redis, storage)
    assert [f.name for f in extracted_files(redis)] == ["a.png"]

    prepared = prepare(redis, storage)

    assert prepared is not None
    files = extracted_files(redis)
    assert [f.name for f in files] == ["a.png", "b.png"]
    assert prepared.extraction.files == files
    assert int(run(redis.hget(keys.quota(OWNER), "bytes"))) == sum(f.size for f in files)
    assert len(calls) == 3  # the first entry was not extracted again
