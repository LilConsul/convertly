"""Records loaded from Redis, files released, and the reuse of earlier results in `plan_item`."""

import asyncio

import fakeredis
import pytest

from convertly_core import __version__
from convertly_core.engine.conversion import CheckedConversion
from convertly_core.infra import keys
from convertly_core.infra.items import plan_item
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    FileRecord,
    reuse_key,
)
from convertly_core.infra.store import load_batch, load_file, load_files, release_files

OWNER = "o"
NOW = 1_000
CHECKED = CheckedConversion(target="jpg", converter="image", queue="fast", options={})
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


def planned(redis):
    return run(
        plan_item(redis, file(), CHECKED, {}, owner=OWNER, now=NOW, capable={}, request_id=None)
    )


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
