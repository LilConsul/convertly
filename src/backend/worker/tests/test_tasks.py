import asyncio
import io
import json
import logging
import threading
import time
from typing import TYPE_CHECKING, override

import pytest
from PIL import Image
from redis.exceptions import ConnectionError as RedisConnectionError
from taskiq import BrokerMessage, InMemoryBroker

from convertly_core.core_settings import CoreSettings
from convertly_core.engine.jobs import CONVERT_TASK
from convertly_core.errors import ConversionCancelledError
from convertly_core.framework import WebpReport
from convertly_core.framework.cancel import cancel_scope, raise_if_cancelled
from convertly_core.infra import keys
from convertly_core.infra.functions.conversions import SUCCEED
from convertly_core.infra.logs import install_request_id
from convertly_core.infra.records import ConversionRecord, ConversionStatus, FileRecord
from convertly_core.settings import Settings, settings
from convertly_worker import heartbeat, tasks

if TYPE_CHECKING:
    from pydantic import JsonValue

LAST = settings.job_max_attempts - 1  # attempts before the job's last one


def run(coro):
    return asyncio.run(coro)


def conversion(redis):
    return ConversionRecord.from_hash("conv1", run(redis.hgetall(keys.conv("conv1"))))


class RecordingBroker(InMemoryBroker):
    """An in-memory broker that remembers what was kicked instead of running it."""

    def __init__(self):
        super().__init__()
        self.kicked: list[BrokerMessage] = []

    @override
    async def kick(self, message):
        self.kicked.append(message)


def process(job, redis, storage, broker=None):
    run(
        tasks.process(
            job.model_dump(mode="json"),
            redis=redis,
            storage=storage,
            worker_id="w1",
            broker=broker or RecordingBroker(),
        )
    )


def succeed_result_sha(args: tuple[object, ...]) -> str:
    assert args
    assert isinstance(args[0], int)
    num_keys = args[0]
    blob_keys = [
        key.removeprefix("blob:")
        for key in args[1 : num_keys + 1]
        if isinstance(key, str) and key.startswith("blob:")
    ]
    assert len(blob_keys) == 1, "SUCCEED must include exactly one result blob key"
    return blob_keys[0]


def test_success_stores_the_result_and_finishes_the_conversion(seed, redis, storage):
    job = seed()

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is ConversionStatus.SUCCEEDED
    assert conv.started_at is not None
    assert conv.finished_at is not None
    assert conv.percent == 100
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


def test_result_name_keeps_zip_folders(seed, redis, storage):
    job = seed()
    run(redis.hset(keys.file("src1"), "name", "photos/a.png"))
    process(job, redis, storage)
    assert run(redis.hget(keys.file(conversion(redis).result_file), "name")) == "photos/a.jpg"


def jpg_bytes() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), (200, 120, 40)).save(buffer, "JPEG", quality=95)
    return buffer.getvalue()


def test_worker_saves_report_of_webp_conversion(seed, redis, storage):
    content = jpg_bytes()
    job = seed(content, target="webp")

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is ConversionStatus.SUCCEEDED
    assert isinstance(conv.report, WebpReport)
    assert conv.report.original_size == len(content)
    assert conv.result_file is not None
    result = FileRecord.from_hash(conv.result_file, run(redis.hgetall(keys.file(conv.result_file))))
    assert result.format == "webp"
    assert conv.report.new_size == result.size


def test_a_conversion_without_report_stores_none(seed, redis, storage):
    job = seed()

    process(job, redis, storage)

    assert not run(redis.hexists(keys.conv("conv1"), "report"))


def test_result_file_expires_with_the_finished_conversion(seed, redis, storage):
    job = seed()
    submitted = conversion(redis).expires_at

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.finished_at is not None
    assert conv.expires_at == conv.finished_at + settings.file_ttl_seconds * 1000
    assert conv.expires_at != submitted
    assert conv.result_file is not None
    result = FileRecord.from_hash(conv.result_file, run(redis.hgetall(keys.file(conv.result_file))))
    assert result.expires_at == conv.expires_at
    assert run(redis.zscore(keys.FILES_EXPIRY, result.id)) == conv.expires_at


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


def test_a_skipped_copy_keeps_the_running_jobs_work_dir(seed, redis, storage):
    job = seed(status=ConversionStatus.IN_PROGRESS, attempts=1, attempt=1)
    partial = job.out_dir / "partial.jpg"
    partial.write_bytes(b"in progress")

    process(job, redis, storage)

    assert partial.read_bytes() == b"in progress"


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


def test_unknown_conversion_is_skipped(seed, redis, storage):
    job = seed()
    run(redis.delete(keys.conv("conv1")))

    process(job, redis, storage)

    assert run(redis.keys("conv:*")) == []


@pytest.mark.parametrize("version", [None, 0, 1, True, "2", 2.5])
def test_malformed_payload_is_dropped(redis, storage, caplog, version):
    broker = RecordingBroker()
    payload = {"schema_version": version}

    run(tasks.process(payload, redis=redis, storage=storage, worker_id="w1", broker=broker))

    assert "malformed" in caplog.text.lower()
    assert broker.kicked == []


def test_newer_schema_version_goes_back_on_the_queue(redis, storage, caplog, monkeypatch):
    monkeypatch.setattr(tasks, "REQUEUE_DELAY_SECONDS", 0)
    broker = RecordingBroker()
    payload: dict[str, JsonValue] = {
        "schema_version": 99,
        "conversion_id": "c9",
        "future_field": [1],
    }

    run(tasks.process(payload, redis=redis, storage=storage, worker_id="w1", broker=broker))

    [message] = broker.kicked
    assert message.task_name == CONVERT_TASK
    assert json.loads(message.message)["args"] == [payload]
    assert "99" in caplog.text
    assert "malformed" not in caplog.text.lower()


def test_result_restores_a_blob_deleted_before_its_reference(seed, redis, storage, monkeypatch):
    job = seed()
    real_save, real_fcall = storage.save_file, redis.fcall

    def blob_already_stored(staged, sha):
        copy = storage.temp_path()
        copy.write_bytes(staged.read_bytes())
        real_save(copy, sha)  # an earlier result with the same content
        return real_save(staged, sha)

    async def scheduler_deletes_first(function, *args):
        if function == SUCCEED.name:
            storage.delete(succeed_result_sha(args))
        return await real_fcall(function, *args)

    monkeypatch.setattr(storage, "save_file", blob_already_stored)
    monkeypatch.setattr(redis, "fcall", scheduler_deletes_first)

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is ConversionStatus.SUCCEEDED
    assert conv.result_file is not None
    result = FileRecord.from_hash(conv.result_file, run(redis.hgetall(keys.file(conv.result_file))))
    assert storage.path(result.sha256).read_bytes()[:2] == b"\xff\xd8"
    assert list((storage.root / "tmp").iterdir()) == []


def test_a_lost_succeed_reply_keeps_the_result_bytes(seed, redis, storage, monkeypatch):
    job = seed()
    real_save, real_fcall = storage.save_file, redis.fcall

    def blob_already_stored(staged, sha):
        copy = storage.temp_path()
        copy.write_bytes(staged.read_bytes())
        real_save(copy, sha)  # an earlier result with the same content
        return real_save(staged, sha)

    async def taken_then_lost(function, *args):
        result = await real_fcall(function, *args)
        if function == SUCCEED.name:
            storage.delete(succeed_result_sha(args))
            raise RedisConnectionError("connection reset")  # and the reply never came
        return result

    monkeypatch.setattr(storage, "save_file", blob_already_stored)
    monkeypatch.setattr(redis, "fcall", taken_then_lost)

    process(job, redis, storage)

    conv = conversion(redis)
    assert conv.status is ConversionStatus.SUCCEEDED
    assert conv.result_file is not None
    result = FileRecord.from_hash(conv.result_file, run(redis.hgetall(keys.file(conv.result_file))))
    assert storage.path(result.sha256).read_bytes()[:2] == b"\xff\xd8"
    assert list((storage.root / "tmp").iterdir()) == []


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
    real_fcall = redis.fcall

    async def flaky_fcall(function, *args):
        if function == SUCCEED.name:
            raise RedisConnectionError("connection reset")
        return await real_fcall(function, *args)

    monkeypatch.setattr(redis, "fcall", flaky_fcall)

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


def stop_when_cancelled(started):
    """A `run_job` that reports progress until its cancel check stops it (at most 10 s)."""

    def fake_run_job(_job, *, cancelled=None, **_kwargs):
        started.set()
        with cancel_scope(cancelled):
            for _ in range(200):
                raise_if_cancelled()  # what Converter.report_progress does first
                time.sleep(0.05)
        raise AssertionError("never cancelled")

    return fake_run_job


def test_cancel_flag_stops_a_running_job(seed, redis, storage, monkeypatch):
    job = seed()
    started = threading.Event()
    monkeypatch.setattr(tasks, "run_job", stop_when_cancelled(started))
    monkeypatch.setattr(tasks, "settings", Settings(_env_file=None, cancel_poll_seconds=0.05))

    async def scenario():
        async with asyncio.TaskGroup() as tg:
            tg.create_task(
                tasks.process(
                    job.model_dump(mode="json"),
                    redis=redis,
                    storage=storage,
                    worker_id="w1",
                    broker=RecordingBroker(),
                )
            )
            assert await asyncio.to_thread(started.wait, 5)
            await redis.hset(keys.conv("conv1"), "cancel", "1")

    begun = time.monotonic()
    run(scenario())

    assert time.monotonic() - begun < 5
    conv = conversion(redis)
    assert conv.status is ConversionStatus.CANCELLED
    assert conv.errors == []
    assert conv.attempts == 1
    assert run(redis.smembers(keys.file_pins("src1"))) == set()
    assert run(redis.zscore(keys.CONVS_RUNNING, "conv1")) is None
    assert not job.out_dir.exists()


def test_cancelled_before_start_never_runs(seed, redis, storage, monkeypatch):
    job = seed(cancel=True)
    ran = []
    monkeypatch.setattr(tasks, "run_job", lambda *a, **_k: ran.append(a))

    process(job, redis, storage)

    assert ran == []
    conv = conversion(redis)
    assert (conv.status, conv.attempts) == (ConversionStatus.CANCELLED, 0)
    assert run(redis.smembers(keys.file_pins("src1"))) == set()


def test_a_cancelled_error_is_never_a_failure_or_a_retry(seed, redis, storage, monkeypatch):
    job = seed()

    def cancelled(*_args, **_kwargs):
        raise ConversionCancelledError("stopped")

    monkeypatch.setattr(tasks, "run_job", cancelled)

    process(job, redis, storage)

    conv = conversion(redis)
    assert (conv.status, conv.errors) == (ConversionStatus.CANCELLED, [])
    assert not run(redis.exists(keys.pending("fast", "owner1")))


def test_conversion_reports_packaging_then_done(seed, redis, storage):
    job = seed()

    process(job, redis, storage)

    entries = [fields for _, fields in run(redis.xrange(keys.conv_events("conv1")))]
    stages = [e["stage"] for e in entries if e.get("event") == "progress"]
    assert "converting" in stages
    assert "packaging" in stages
    assert stages.index("converting") < stages.index("packaging")
    assert entries[-1]["event"] == "done"
    assert entries[-1]["status"] == "succeeded"


def deadline_settings(timeout=0.2):
    return Settings(
        _env_file=None,
        conversion_timeout_seconds=timeout,
        cancel_poll_seconds=0.05,
        core=CoreSettings(tool_timeout_seconds=0.1, media_timeout_seconds=0.1),
    )


def run_with_cancel(job, redis, storage, *, cancel_after=None):
    """Process `job`; set the cancel flag `cancel_after` seconds after the job started."""

    async def scenario():
        async with asyncio.TaskGroup() as tg:
            tg.create_task(
                tasks.process(
                    job.model_dump(mode="json"),
                    redis=redis,
                    storage=storage,
                    worker_id="w1",
                    broker=RecordingBroker(),
                )
            )
            if cancel_after is not None:
                await asyncio.sleep(cancel_after)
                await redis.hset(keys.conv("conv1"), "cancel", "1")

    run(scenario())


def sleeper(seconds):
    """A `run_job` that ignores the cancel check and sleeps."""

    def fake_run_job(_job, **_kwargs):
        time.sleep(seconds)
        raise AssertionError("not reached when the grace is short")

    return fake_run_job


def assert_timed_out(redis, seconds):
    conv = conversion(redis)
    assert conv.status is ConversionStatus.FAILED
    assert [(e["code"], e["message"]) for e in conv.errors] == [
        ("timeout", f"The conversion took longer than {seconds} seconds.")
    ]
    assert run(redis.smembers(keys.file_pins("src1"))) == set()


def test_deadline_fails_with_timeout(seed, redis, storage, monkeypatch):
    job = seed()
    monkeypatch.setattr(tasks, "run_job", stop_when_cancelled(threading.Event()))
    monkeypatch.setattr(tasks, "settings", deadline_settings(0.2))

    begun = time.monotonic()
    run_with_cancel(job, redis, storage)

    assert time.monotonic() - begun < 5
    assert_timed_out(redis, 0.2)


def test_timeout_message_prints_whole_seconds_without_a_fraction(seed, redis, storage, monkeypatch):
    job = seed()
    monkeypatch.setattr(tasks, "run_job", stop_when_cancelled(threading.Event()))
    monkeypatch.setattr(tasks, "settings", deadline_settings(1.0))

    run_with_cancel(job, redis, storage)

    assert_timed_out(redis, 1)


def test_cancel_before_deadline_is_cancelled(seed, redis, storage, monkeypatch):
    job = seed()
    started = threading.Event()
    monkeypatch.setattr(tasks, "run_job", stop_when_cancelled(started))
    monkeypatch.setattr(tasks, "settings", deadline_settings(30))

    run_with_cancel(job, redis, storage, cancel_after=0.1)

    conv = conversion(redis)
    assert (conv.status, conv.errors) == (ConversionStatus.CANCELLED, [])


def test_cancel_after_deadline_is_timeout(seed, redis, storage, monkeypatch):
    job = seed()

    def late_cancel_run_job(_job, *, cancelled=None, **_kwargs):
        with cancel_scope(cancelled):
            time.sleep(0.5)  # the deadline fires at 0.2 s and sets the flag; we ignore it
            raise ConversionCancelledError("stopped")

    monkeypatch.setattr(tasks, "run_job", late_cancel_run_job)
    monkeypatch.setattr(tasks, "settings", deadline_settings(0.2))

    run_with_cancel(job, redis, storage, cancel_after=0.35)

    assert_timed_out(redis, 0.2)
    assert run(redis.zscore(keys.CONVS_RUNNING, "conv1")) is None


def test_a_result_after_the_deadline_is_still_a_timeout(seed, redis, storage, monkeypatch):
    job = seed()
    real = tasks.run_job

    def slow_success(job_, **kwargs):
        time.sleep(0.4)
        return real(job_, **kwargs)

    monkeypatch.setattr(tasks, "run_job", slow_success)
    monkeypatch.setattr(tasks, "settings", deadline_settings(0.2))

    run_with_cancel(job, redis, storage)

    assert_timed_out(redis, 0.2)


def test_another_error_after_the_deadline_is_a_timeout(seed, redis, storage, monkeypatch):
    job = seed()

    def late_crash(*_args, **_kwargs):
        time.sleep(0.4)
        raise RuntimeError("boom")

    monkeypatch.setattr(tasks, "run_job", late_crash)
    monkeypatch.setattr(tasks, "settings", deadline_settings(0.2))

    run_with_cancel(job, redis, storage)

    assert_timed_out(redis, 0.2)


def test_stuck_thread_finished_after_grace(seed, redis, storage, monkeypatch, caplog):
    job = seed()
    monkeypatch.setattr(tasks, "run_job", sleeper(1.5))
    monkeypatch.setattr(tasks, "settings", deadline_settings(0.2))
    monkeypatch.setattr(tasks, "_DEADLINE_GRACE_SECONDS", 0.1)

    async def timed():
        begun = time.monotonic()
        await tasks.process(
            job.model_dump(mode="json"),
            redis=redis,
            storage=storage,
            worker_id="w1",
            broker=RecordingBroker(),
        )
        return time.monotonic() - begun

    with caplog.at_level(logging.ERROR, logger="convertly_worker.tasks"):
        elapsed = run(timed())

    assert elapsed < 1.2  # did not wait for the 1.5 s thread
    assert_timed_out(redis, 0.2)
    assert any(r.levelno == logging.ERROR for r in caplog.records)
    assert run(redis.zscore(keys.CONVS_RUNNING, "conv1")) is None


@pytest.mark.integration
def test_media_zip_uses_the_uploaded_name(seed, redis, storage, tmp_path):
    import base64
    from zipfile import ZipFile

    from convertly_core import convert
    from convertly_core.framework.requirements import PANDOC

    if (reason := PANDOC.missing_reason()) is not None:
        pytest.skip(reason)
    image = base64.b64encode(jpg_bytes()).decode("ascii")
    source = tmp_path / "input.md"
    source.write_text(f"![Image](data:image/jpeg;base64,{image})\n", encoding="utf-8")
    document = convert(source, "docx").output
    job = seed(document.read_bytes(), target="md")
    run(redis.hset(keys.file("src1"), "name", "reports/Q1 results.docx"))
    process(job, redis, storage)
    result_id = conversion(redis).result_file
    assert result_id is not None
    result = FileRecord.from_hash(result_id, run(redis.hgetall(keys.file(result_id))))
    assert result.name == "reports/Q1 results.zip"
    with ZipFile(storage.path(result.sha256)) as archive:
        assert b"media/" in archive.read("Q1 results.md")
