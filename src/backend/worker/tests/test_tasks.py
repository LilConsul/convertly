import asyncio
import logging

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from convertly_core.infra import keys
from convertly_core.infra.logs import install_request_id
from convertly_core.infra.records import ConversionRecord, ConversionStatus, FileRecord
from convertly_core.infra.scripts import SUCCEED
from convertly_core.settings import settings
from convertly_worker import heartbeat, tasks

LAST = settings.job_max_attempts - 1  # attempts before the job's last one


def run(coro):
    return asyncio.run(coro)


def conversion(redis):
    return ConversionRecord.from_hash("conv1", run(redis.hgetall(keys.conv("conv1"))))


def process(job, redis, storage):
    run(tasks.process(job.model_dump(mode="json"), redis=redis, storage=storage, worker_id="w1"))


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
    job = seed(attempts=LAST)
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


def test_a_redelivered_running_job_is_skipped(seed, redis, storage):
    job = seed(status=ConversionStatus.IN_PROGRESS, attempts=1, attempt=1)

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is ConversionStatus.IN_PROGRESS
    assert conv.result_file is None
    assert set(run(redis.keys("file:*"))) == {"file:src1", "file:src1:pins"}


def crash(*_args, **_kwargs):
    raise RuntimeError("secret /internal/path")


def test_a_crash_is_retried_while_attempts_remain(seed, redis, storage, monkeypatch):
    job = seed()
    monkeypatch.setattr(tasks, "run_job", crash)

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is ConversionStatus.NOT_STARTED
    assert conv.attempts == 1
    assert conv.errors == []
    assert run(redis.lindex(keys.pending("fast", "owner1"), 0)) == "conv1"
    assert run(redis.lrange(keys.pending_sessions("fast"), 0, -1)) == ["owner1"]
    assert run(redis.smembers(keys.file_pins("src1"))) == {"conv1"}


def test_the_last_crash_fails_the_conversion(seed, redis, storage, monkeypatch):
    job = seed(attempts=LAST)
    monkeypatch.setattr(tasks, "run_job", crash)

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.attempts == settings.job_max_attempts
    assert conv.status is ConversionStatus.FAILED
    assert conv.errors[0]["code"] == "conversion_failed"
    assert not run(redis.exists(keys.pending("fast", "owner1")))


def test_a_conversion_error_is_never_retried(seed, redis, storage):
    job = seed(content=b"\x89PNG\r\n\x1a\n not really a png")

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.attempts == 1
    assert conv.status is ConversionStatus.FAILED
    assert not run(redis.exists(keys.pending("fast", "owner1")))


def test_a_cancelled_conversion_is_not_run(seed, redis, storage):
    job = seed(cancel=True)

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is ConversionStatus.CANCELLED
    assert conv.attempts == 0
    assert conv.result_file is None
    assert run(redis.smembers(keys.file_pins("src1"))) == set()


def test_unknown_conversion_is_skipped(seed, redis, storage):
    job = seed()
    run(redis.delete(keys.conv("conv1")))

    process(job, redis, storage)

    assert run(redis.keys("conv:*")) == []


def test_malformed_payload_is_dropped(redis, storage, caplog):
    run(tasks.process({"schema_version": 99}, redis=redis, storage=storage, worker_id="w1"))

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
    job = seed(attempts=LAST)

    def disk_full(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(storage, "save_file", disk_full)

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is ConversionStatus.FAILED
    assert conv.errors[0]["code"] == "conversion_failed"
    assert run(redis.smembers(keys.file_pins("src1"))) == set()


def test_redis_error_storing_the_result_fails_and_unpins(seed, redis, storage, monkeypatch):
    job = seed(attempts=LAST)
    real_eval = redis.eval

    async def flaky_eval(script, *args):
        if script == SUCCEED:
            raise RedisConnectionError("connection reset")
        return await real_eval(script, *args)

    monkeypatch.setattr(redis, "eval", flaky_eval)

    process(job, redis, storage)

    assert conversion(redis).status is ConversionStatus.FAILED
    assert run(redis.smembers(keys.file_pins("src1"))) == set()


def test_a_running_job_is_listed_as_current_until_it_ends(seed, redis, storage, monkeypatch):
    job = seed()
    seen = []

    def spy(*_args, **_kwargs):
        seen.append(set(heartbeat.CURRENT_JOBS))
        raise RuntimeError("stop here")

    monkeypatch.setattr(tasks, "run_job", spy)
    monkeypatch.setattr(heartbeat, "CURRENT_JOBS", set())

    process(job, redis, storage)

    assert seen == [{"conv1"}]
    assert set() == heartbeat.CURRENT_JOBS
