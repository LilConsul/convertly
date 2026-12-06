import asyncio
import logging

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from convertly_core.infra import keys
from convertly_core.infra.logs import install_request_id
from convertly_core.infra.records import ConversionRecord, ConversionStatus, FileRecord
from convertly_worker import tasks


def run(coro):
    return asyncio.run(coro)


def conversion(redis):
    return ConversionRecord.from_hash("conv1", run(redis.hgetall(keys.conv("conv1"))))


def process(job, redis, storage):
    run(tasks.process(job.model_dump(mode="json"), redis=redis, storage=storage))


def test_success_stores_the_result_and_finishes_the_conversion(seed, redis, storage):
    job = seed()

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is ConversionStatus.SUCCEEDED
    assert conv.started_at is not None
    assert conv.finished_at is not None
    assert (conv.stage, conv.percent) == ("done", 100)
    assert conv.result_file is not None
    result = FileRecord.from_hash(conv.result_file, run(redis.hgetall(keys.file(conv.result_file))))
    assert result.kind == "result"
    assert result.owner == "owner1"
    assert result.format == "jpg"
    assert result.name == "holiday photo.jpg"
    assert result.expires_at == conv.expires_at
    assert storage.path(result.sha256).read_bytes()[:2] == b"\xff\xd8"
    assert run(redis.hget(keys.blob(result.sha256), "refs")) == "1"
    assert run(redis.zscore(keys.files_owner("owner1"), result.id)) is not None
    assert run(redis.zscore(keys.FILES_EXPIRY, result.id)) == result.expires_at


def test_success_removes_the_pin_and_the_work_dir(seed, redis, storage):
    job = seed()

    process(job, redis, storage)

    assert run(redis.smembers(keys.file_pins("src1"))) == set()
    assert not job.out_dir.exists()


def test_conversion_error_fails_with_the_error_model(seed, redis, storage):
    job = seed(content=b"\x89PNG\r\n\x1a\n not really a png")

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is ConversionStatus.FAILED
    assert conv.errors[0]["code"] == "invalid_input"
    assert conv.errors[0]["message"]
    assert str(storage.root) not in conv.errors[0]["message"]
    assert conv.result_file is None
    assert run(redis.smembers(keys.file_pins("src1"))) == set()


def test_invalid_options_fail_the_conversion(seed, redis, storage):
    job = seed(options={"quality": 500})

    process(job, redis, storage)

    assert conversion(redis).errors[0]["code"] == "invalid_options"


def test_unexpected_crash_fails_without_internals(seed, redis, storage, monkeypatch):
    job = seed()

    def crash(*_args, **_kwargs):
        raise RuntimeError("secret /internal/path")

    monkeypatch.setattr(tasks, "run_job", crash)

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is ConversionStatus.FAILED
    assert conv.errors[0]["code"] == "conversion_failed"
    assert "secret" not in conv.errors[0]["message"]
    assert run(redis.smembers(keys.file_pins("src1"))) == set()


@pytest.mark.parametrize("status", [ConversionStatus.SUCCEEDED, ConversionStatus.FAILED])
def test_a_finished_conversion_is_never_moved_back(seed, redis, storage, status):
    job = seed(status=status)

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is status
    assert conv.result_file is None
    assert set(run(redis.keys("file:*"))) == {"file:src1", "file:src1:pins"}


def test_a_redelivered_running_job_runs_again(seed, redis, storage):
    job = seed(status=ConversionStatus.IN_PROGRESS)

    process(job, redis, storage)

    assert conversion(redis).status is ConversionStatus.SUCCEEDED


def test_unknown_conversion_is_skipped(seed, redis, storage):
    job = seed()
    run(redis.delete(keys.conv("conv1")))

    process(job, redis, storage)

    assert run(redis.keys("conv:*")) == []


def test_malformed_payload_is_dropped(redis, storage, caplog):
    run(tasks.process({"schema_version": 99}, redis=redis, storage=storage))

    assert "malformed" in caplog.text.lower()


def test_logs_carry_the_request_id(seed, redis, storage, caplog):
    install_request_id()
    job = seed()

    with caplog.at_level(logging.INFO, logger="convertly_worker"):
        process(job, redis, storage)

    ids = {
        r.__dict__.get("request_id")
        for r in caplog.records
        if r.name.startswith("convertly_worker")
    }
    assert ids == {"req-7"}


def test_storage_error_after_converting_fails_and_unpins(seed, redis, storage, monkeypatch):
    job = seed()

    def disk_full(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(storage, "save_file", disk_full)

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is ConversionStatus.FAILED
    assert conv.errors[0]["code"] == "conversion_failed"
    assert run(redis.smembers(keys.file_pins("src1"))) == set()


def test_redis_error_storing_the_result_fails_and_unpins(seed, redis, storage, monkeypatch):
    job = seed()
    real_eval = redis.eval

    async def flaky_eval(script, *args):
        if script == tasks._SUCCEED:
            raise RedisConnectionError("connection reset")
        return await real_eval(script, *args)

    monkeypatch.setattr(redis, "eval", flaky_eval)

    process(job, redis, storage)

    assert conversion(redis).status is ConversionStatus.FAILED
    assert run(redis.smembers(keys.file_pins("src1"))) == set()
