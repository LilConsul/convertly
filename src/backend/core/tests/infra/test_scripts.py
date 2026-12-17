import json

import fakeredis
import pytest

from convertly_core.errors import BatchErrorCode
from convertly_core.framework import WebpReport
from convertly_core.infra import keys
from convertly_core.infra.records import (
    BatchError,
    BatchRecord,
    BatchStatus,
    ConversionRecord,
    ConversionStatus,
    FileRecord,
    ProgressStage,
    StoredError,
    now_ms,
)
from convertly_core.infra.scripts import (
    ADVANCE,
    CANCEL,
    CLAIM_ORPHAN,
    CREATE_BATCH,
    CREATE_UNPACKED,
    END_UNPACK,
    EVENTS_MAXLEN,
    FINISH,
    PROGRESS,
    RELEASE_FILE,
    REQUEUE,
    START,
    SUCCEED,
    TAKE_FILE,
    TAKE_UPLOAD,
    CreateBatchOutcome,
    TakeUploadOutcome,
    advance_args,
    cancel_args,
    claim_orphan_args,
    create_batch_args,
    create_unpacked_args,
    end_unpack_args,
    finish_args,
    finished_expiry,
    flatten,
    progress_args,
    release_file_args,
    requeue_args,
    start_args,
    succeed_args,
    take_file_args,
    take_upload_args,
)
from convertly_core.settings import settings
from core.tests.infra.factories import zip_batch

SHA = "a" * 64
# A real time: a finishing script expires the conversion FILE_TTL after it, so it must be ahead.
NOW = now_ms()
TTL = settings.file_ttl_seconds * 1000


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


def live_file(file_id: str, *, size: int = 10, expires_at: int = NOW + TTL) -> FileRecord:
    """A file whose `expires_at` is ahead, so the quota key's expiry is not in the past."""
    return make_file(file_id).model_copy(update={"size": size, "expires_at": expires_at})


def used(redis: fakeredis.FakeRedis, owner: str = "o") -> int:
    return int(redis.hget(keys.quota(owner), "bytes") or 0)


def test_take_adds_size_and_extends_expiry(redis: fakeredis.FakeRedis) -> None:
    take(redis, live_file("f1", size=10, expires_at=NOW + TTL))

    assert used(redis) == 10
    assert redis.pexpiretime(keys.quota("o")) == NOW + TTL

    take(redis, live_file("f2", size=5, expires_at=NOW + 2 * TTL))
    assert used(redis) == 15
    assert redis.pexpiretime(keys.quota("o")) == NOW + 2 * TTL

    take(redis, live_file("f3", size=1, expires_at=NOW + TTL // 2))
    assert used(redis) == 16
    assert redis.pexpiretime(keys.quota("o")) == NOW + 2 * TTL  # never shortened


def test_release_subtracts(redis: fakeredis.FakeRedis) -> None:
    first, second = live_file("f1", size=10), live_file("f2", size=4)
    take(redis, first)
    take(redis, second)

    assert release(redis, first) == 1

    assert used(redis) == 4


def test_release_never_below_zero(redis: fakeredis.FakeRedis) -> None:
    record = live_file("f1", size=10)
    take(redis, record)

    assert release(redis, record) == 1
    assert release(redis, record) == 0  # already gone: nothing subtracted twice
    assert used(redis) == 0

    take(redis, record)
    redis.hincrby(keys.quota("o"), "bytes", -7)  # a lost or raced update
    assert release(redis, record) == 1
    assert used(redis) == 0
    assert not redis.exists(keys.quota("o"))  # never left behind without an expiry


def test_release_after_the_quota_expired_leaves_no_key(redis: fakeredis.FakeRedis) -> None:
    record = live_file("f1", size=10)
    take(redis, record)
    redis.delete(keys.quota("o"))  # expired before the sweep released the file

    assert release(redis, record, owner=None) == 1

    assert not redis.exists(keys.quota("o"))


def test_result_over_quota_is_stored(redis: fakeredis.FakeRedis) -> None:
    redis.hset(keys.quota("o"), "bytes", settings.session_storage_quota)
    conv = running(redis)
    result = live_file("r1", size=10).model_copy(update={"kind": "result", "created_at": NOW})
    script_keys, argv = succeed_args(conv, result, worker="w1", now=NOW, report=None)

    assert redis.eval(SUCCEED, len(script_keys), *script_keys, *argv) == 1

    assert redis.hget(keys.file("r1"), "kind") == "result"
    assert used(redis) == settings.session_storage_quota + 10


def make_conv(**changes: object) -> ConversionRecord:
    fields: dict[str, object] = {
        "id": "c1",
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


def store(redis: fakeredis.FakeRedis, conv: ConversionRecord) -> None:
    redis.hset(keys.conv(conv.id), items=flatten(conv.to_hash()))
    redis.sadd(keys.file_pins(conv.source_file), conv.id)


def load(redis: fakeredis.FakeRedis, conv_id: str = "c1") -> ConversionRecord:
    fields = redis.hgetall(keys.conv(conv_id))
    return ConversionRecord.from_hash(conv_id, {str(k): str(v) for k, v in fields.items()})


def start(redis: fakeredis.FakeRedis, *, attempt: int, worker: str = "w1", now: int = 2_000) -> int:
    script_keys, argv = start_args(make_conv(), attempt=attempt, worker=worker, now=now)
    return int(redis.eval(START, len(script_keys), *script_keys, *argv))


def test_start_takes_the_next_attempt_only(redis: fakeredis.FakeRedis) -> None:
    store(redis, make_conv())

    assert start(redis, attempt=1) == 1
    conv = load(redis)
    assert conv.status is ConversionStatus.IN_PROGRESS
    assert (conv.attempts, conv.worker, conv.started_at) == (1, "w1", 2_000)
    assert (conv.stage, conv.percent) == ("converting", 0)
    assert redis.zscore(keys.CONVS_RUNNING, "c1") == 2_000

    assert start(redis, attempt=1, worker="w2") == 0
    assert start(redis, attempt=3, worker="w2") == 0
    assert load(redis).worker == "w1"


def test_start_clears_the_queue_position(redis: fakeredis.FakeRedis) -> None:
    store(redis, make_conv(queue_position=3))

    assert start(redis, attempt=1) == 1

    assert load(redis).queue_position is None


def test_start_never_reopens_a_finished_conversion(redis: fakeredis.FakeRedis) -> None:
    store(redis, make_conv(status=ConversionStatus.SUCCEEDED, attempts=1))

    assert start(redis, attempt=2) == 0
    assert load(redis).status is ConversionStatus.SUCCEEDED


def test_start_refuses_a_cancelled_conversion(redis: fakeredis.FakeRedis) -> None:
    store(redis, make_conv(cancel=True))

    assert start(redis, attempt=1) == -1

    conv = load(redis)
    assert conv.status is ConversionStatus.NOT_STARTED
    assert conv.attempts == 0
    assert redis.zscore(keys.CONVS_RUNNING, "c1") is None


def test_start_leaves_a_running_cancel_to_its_worker(redis: fakeredis.FakeRedis) -> None:
    running(redis, cancel=True)

    assert start(redis, attempt=1, worker="w2") == 0  # a duplicate, not a cancel

    conv = load(redis)
    assert (conv.status, conv.worker, conv.cancel) == (ConversionStatus.IN_PROGRESS, "w1", True)


def running(redis: fakeredis.FakeRedis, **changes: object) -> ConversionRecord:
    conv = make_conv(
        status=ConversionStatus.IN_PROGRESS, attempts=1, worker="w1", started_at=2_000, **changes
    )
    store(redis, conv)
    redis.zadd(keys.CONVS_RUNNING, {conv.id: 2_000})
    return conv


def succeed(
    redis: fakeredis.FakeRedis,
    conv: ConversionRecord,
    *,
    worker: str = "w1",
    now: int = NOW,
    report: WebpReport | None = None,
) -> int:
    result = make_file("r1").model_copy(update={"kind": "result", "created_at": now})
    script_keys, argv = succeed_args(conv, result, worker=worker, now=now, report=report)
    return int(redis.eval(SUCCEED, len(script_keys), *script_keys, *argv))


def test_succeed_stores_the_result_and_expires_the_conversion(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis, reuse_key="k1")

    assert succeed(redis, conv) == 1

    done = load(redis)
    assert done.status is ConversionStatus.SUCCEEDED
    assert (done.result_file, done.finished_at, done.percent) == ("r1", NOW, 100)
    assert redis.hget(keys.file("r1"), "kind") == "result"
    assert redis.smembers(keys.file_pins("src")) == set()
    assert redis.zscore(keys.CONVS_RUNNING, "c1") is None
    assert redis.pttl(keys.conv("c1")) > 0
    assert redis.get(keys.reuse("o", "k1")) == "c1"
    assert redis.pttl(keys.reuse("o", "k1")) > 0


def test_succeed_clears_the_queue_position(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis, queue_position=2)

    assert succeed(redis, conv) == 1

    assert load(redis).queue_position is None


REPORT = WebpReport(original_size=1_000, new_size=400, mode="lossy", quality=78, ssim=0.973)


def test_succeed_stores_report(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis, reuse_key="k1")

    assert succeed(redis, conv, report=REPORT) == 1

    stored = redis.hget(keys.conv("c1"), "report")
    assert stored is not None
    assert json.loads(stored) == REPORT.model_dump(mode="json")
    assert load(redis).report == REPORT
    assert redis.hget(keys.conv("c1"), "result_file") == "r1"  # the file arguments still line up
    assert redis.get(keys.reuse("o", "k1")) == "c1"


def test_succeed_without_report_leaves_field_absent(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)

    assert succeed(redis, conv) == 1

    assert not redis.hexists(keys.conv("c1"), "report")
    assert load(redis).report is None


def test_succeed_needs_the_running_worker(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)

    assert succeed(redis, conv, worker="w2") == 0

    assert redis.keys("file:*") == [keys.file_pins("src")]
    assert load(redis).status is ConversionStatus.IN_PROGRESS
    assert redis.zscore(keys.CONVS_RUNNING, "c1") == 2_000


def finish(
    redis: fakeredis.FakeRedis,
    conv: ConversionRecord,
    status: ConversionStatus,
    *,
    worker: str | None = "w1",
    now: int = NOW,
) -> int:
    error = StoredError(code="conversion_failed", message="Boom.")
    script_keys, argv = finish_args(conv, status, worker=worker, errors=[error], now=now)
    return int(redis.eval(FINISH, len(script_keys), *script_keys, *argv))


def test_finish_sets_a_ttl_and_unpins(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)

    assert finish(redis, conv, ConversionStatus.FAILED) == 1

    done = load(redis)
    assert done.status is ConversionStatus.FAILED
    assert done.errors == [{"code": "conversion_failed", "message": "Boom."}]
    assert done.finished_at == NOW
    assert redis.pttl(keys.conv("c1")) > 0
    assert redis.smembers(keys.file_pins("src")) == set()
    assert redis.zscore(keys.CONVS_RUNNING, "c1") is None


def test_finish_needs_the_running_worker(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)

    assert finish(redis, conv, ConversionStatus.FAILED, worker="w2") == 0

    assert load(redis).status is ConversionStatus.IN_PROGRESS
    assert redis.pttl(keys.conv("c1")) == -1


def test_finish_without_a_worker_cancels_a_queued_conversion(redis: fakeredis.FakeRedis) -> None:
    conv = make_conv()
    store(redis, conv)
    redis.rpush(keys.pending("fast", "o"), "c0", "c1")

    assert finish(redis, conv, ConversionStatus.CANCELLED, worker=None) == 1

    assert load(redis).status is ConversionStatus.CANCELLED
    assert redis.lrange(keys.pending("fast", "o"), 0, -1) == ["c0"]
    assert redis.smembers(keys.file_pins("src")) == set()


def test_finish_clears_the_queue_position(redis: fakeredis.FakeRedis) -> None:
    conv = make_conv(queue_position=3)
    store(redis, conv)
    redis.rpush(keys.pending("fast", "o"), "c1")

    assert finish(redis, conv, ConversionStatus.CANCELLED, worker=None) == 1

    assert load(redis).queue_position is None


def test_finish_never_moves_a_finished_conversion(redis: fakeredis.FakeRedis) -> None:
    conv = make_conv(status=ConversionStatus.SUCCEEDED)
    store(redis, conv)

    assert finish(redis, conv, ConversionStatus.FAILED, worker=None) == 0
    assert load(redis).status is ConversionStatus.SUCCEEDED


def requeue(
    redis: fakeredis.FakeRedis, conv: ConversionRecord, *, worker: str | None = "w1"
) -> int:
    script_keys, argv = requeue_args(conv, worker=worker)
    return int(redis.eval(REQUEUE, len(script_keys), *script_keys, *argv))


def test_requeue_puts_the_job_first_in_its_session(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)
    redis.rpush(keys.pending("fast", "o"), "c2")
    redis.rpush(keys.pending_sessions("fast"), "other", "o")

    assert requeue(redis, conv) == 1

    assert redis.lrange(keys.pending("fast", "o"), 0, -1) == ["c1", "c2"]
    assert redis.lrange(keys.pending_sessions("fast"), 0, -1) == ["other", "o"]
    back = load(redis)
    assert back.status is ConversionStatus.NOT_STARTED
    assert back.attempts == 1
    assert back.worker is None
    assert (back.stage, back.percent, back.step, back.started_at) == (
        ProgressStage.QUEUED,
        None,
        None,
        None,
    )
    assert redis.zscore(keys.CONVS_RUNNING, "c1") is None
    assert redis.smembers(keys.file_pins("src")) == {"c1"}


def test_requeue_adds_the_session_once(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)

    assert requeue(redis, conv, worker=None) == 1

    assert redis.lrange(keys.pending_sessions("fast"), 0, -1) == ["o"]


def test_requeue_needs_the_running_worker(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)

    assert requeue(redis, conv, worker="w2") == 0

    assert load(redis).status is ConversionStatus.IN_PROGRESS
    assert not redis.exists(keys.pending("fast", "o"))


def test_finish_sets_only_failed_or_cancelled() -> None:
    with pytest.raises(ValueError, match="failed or cancelled"):
        finish_args(make_conv(), ConversionStatus.SUCCEEDED, worker=None, errors=[], now=1)


def advance(redis: fakeredis.FakeRedis, owner: str, conv_id: str | None) -> int:
    script_keys, argv = advance_args("fast", owner, conv_id)
    return int(redis.eval(ADVANCE, len(script_keys), *script_keys, *argv))


def test_advance_pops_the_head_and_rotates_the_session(redis: fakeredis.FakeRedis) -> None:
    redis.rpush(keys.pending("fast", "a"), "a1", "a2")
    redis.rpush(keys.pending_sessions("fast"), "a", "b")

    assert advance(redis, "a", "a1") == 1

    assert redis.lrange(keys.pending("fast", "a"), 0, -1) == ["a2"]
    assert redis.lrange(keys.pending_sessions("fast"), 0, -1) == ["b", "a"]


def test_advance_keeps_a_head_that_changed(redis: fakeredis.FakeRedis) -> None:
    # A retry went to the front between the peek and the advance: it must not be dropped.
    redis.rpush(keys.pending("fast", "a"), "retry", "a1")
    redis.rpush(keys.pending_sessions("fast"), "a", "b")

    advance(redis, "a", "a1")

    assert redis.lrange(keys.pending("fast", "a"), 0, -1) == ["retry", "a1"]
    assert redis.lrange(keys.pending_sessions("fast"), 0, -1) == ["b", "a"]


def test_advance_drops_a_session_with_nothing_left(redis: fakeredis.FakeRedis) -> None:
    redis.rpush(keys.pending("fast", "a"), "a1")
    redis.rpush(keys.pending_sessions("fast"), "a", "b")

    advance(redis, "a", "a1")
    assert redis.lrange(keys.pending_sessions("fast"), 0, -1) == ["b"]

    advance(redis, "b", None)  # b's list was already empty
    assert not redis.exists(keys.pending_sessions("fast"))


def cancel(redis: fakeredis.FakeRedis, conv: ConversionRecord, *, now: int = NOW) -> str:
    script_keys, argv = cancel_args(conv, now=now)
    return str(redis.eval(CANCEL, len(script_keys), *script_keys, *argv))


def test_cancel_finishes_a_queued_conversion(redis: fakeredis.FakeRedis) -> None:
    conv = make_conv(queue_position=2)
    store(redis, conv)
    redis.rpush(keys.pending("fast", "o"), "c0", "c1")

    assert cancel(redis, conv) == "cancelled"

    done = load(redis)
    assert done.status is ConversionStatus.CANCELLED
    assert (done.errors, done.finished_at, done.queue_position) == ([], NOW, None)
    assert redis.lrange(keys.pending("fast", "o"), 0, -1) == ["c0"]
    assert redis.smembers(keys.file_pins("src")) == set()
    assert redis.pexpiretime(keys.conv("c1")) == NOW + TTL


def test_cancel_asks_a_running_conversion_to_stop(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)

    assert cancel(redis, conv) == "requested"

    still = load(redis)
    assert (still.status, still.cancel) == (ConversionStatus.IN_PROGRESS, True)
    assert redis.smembers(keys.file_pins("src")) == {"c1"}
    assert redis.zscore(keys.CONVS_RUNNING, "c1") == 2_000


@pytest.mark.parametrize(
    "status", [ConversionStatus.SUCCEEDED, ConversionStatus.FAILED, ConversionStatus.CANCELLED]
)
def test_cancel_leaves_a_finished_conversion(
    redis: fakeredis.FakeRedis, status: ConversionStatus
) -> None:
    conv = make_conv(status=status)
    store(redis, conv)

    assert cancel(redis, conv) == status

    assert load(redis) == conv


def test_cancel_of_a_missing_conversion_is_empty(redis: fakeredis.FakeRedis) -> None:
    assert cancel(redis, make_conv()) == ""


def claim(redis: fakeredis.FakeRedis, *, older_than: int | None = 1_000) -> int:
    script_keys, argv = claim_orphan_args(SHA, older_than=older_than)
    return int(redis.eval(CLAIM_ORPHAN, len(script_keys), *script_keys, *argv))


def test_claim_orphan_takes_a_blob_orphaned_before_the_cutoff(redis: fakeredis.FakeRedis) -> None:
    redis.hset(keys.blob(SHA), mapping={"refs": 0, "size": 10})
    redis.zadd(keys.BLOBS_ORPHAN, {SHA: 900})

    assert claim(redis) == 1

    assert not redis.exists(keys.blob(SHA))
    assert redis.zscore(keys.BLOBS_ORPHAN, SHA) is None


def test_claim_orphan_waits_for_the_grace(redis: fakeredis.FakeRedis) -> None:
    redis.hset(keys.blob(SHA), mapping={"refs": 0, "size": 10})
    redis.zadd(keys.BLOBS_ORPHAN, {SHA: 1_100})

    assert claim(redis) == 0

    assert redis.exists(keys.blob(SHA))
    assert redis.zscore(keys.BLOBS_ORPHAN, SHA) == 1_100


def test_claim_orphan_leaves_a_blob_in_use(redis: fakeredis.FakeRedis) -> None:
    redis.hset(keys.blob(SHA), mapping={"refs": 1, "size": 10})
    redis.zadd(keys.BLOBS_ORPHAN, {SHA: 900})

    assert claim(redis) == 0

    assert redis.hget(keys.blob(SHA), "refs") == "1"
    assert redis.zscore(keys.BLOBS_ORPHAN, SHA) is None


def test_claim_orphan_leaves_a_rescued_blob(redis: fakeredis.FakeRedis) -> None:
    redis.zadd(keys.BLOBS_ORPHAN, {SHA: 900})
    take(redis, make_file())

    assert claim(redis) == 0

    assert redis.hget(keys.blob(SHA), "refs") == "1"


def test_claim_orphan_without_a_cutoff_takes_only_an_unknown_blob(
    redis: fakeredis.FakeRedis,
) -> None:
    assert claim(redis, older_than=None) == 1

    redis.hset(keys.blob(SHA), mapping={"refs": 0, "size": 10})
    assert claim(redis, older_than=None) == 0
    assert redis.exists(keys.blob(SHA))


CONV_EVENTS = keys.conv_events("c1")
SESSION_EVENTS = keys.session_events("o")


def entries(redis: fakeredis.FakeRedis, stream: str) -> list[dict[str, str]]:
    items = redis.xrange(stream) or []
    return [{str(k): str(v) for k, v in (fields or {}).items()} for _, fields in items]


def progress(
    redis: fakeredis.FakeRedis,
    conv: ConversionRecord,
    *,
    worker: str = "w1",
    stage: ProgressStage = ProgressStage.CONVERTING,
    step: str | None = None,
    percent: int = 10,
) -> int:
    script_keys, argv = progress_args(conv, worker=worker, stage=stage, step=step, percent=percent)
    return int(redis.eval(PROGRESS, len(script_keys), *script_keys, *argv))


def test_start_emits_converting(redis: fakeredis.FakeRedis) -> None:
    store(redis, make_conv())

    assert start(redis, attempt=1) == 1

    expected = {"event": "progress", "conversion_id": "c1", "stage": "converting", "percent": "0"}
    assert entries(redis, CONV_EVENTS) == [expected]
    assert entries(redis, SESSION_EVENTS) == [expected]
    assert redis.hget(keys.conv("c1"), "stage") == "converting"
    assert redis.pttl(CONV_EVENTS) > 0


def test_requeue_emits_queued(redis: fakeredis.FakeRedis) -> None:
    conv = make_conv()
    store(redis, conv)
    start(redis, attempt=1)

    assert requeue(redis, conv) == 1

    back = load(redis)
    assert back.stage is ProgressStage.QUEUED
    assert (back.percent, back.step) == (None, None)
    last = {"event": "progress", "conversion_id": "c1", "stage": "queued"}
    assert entries(redis, CONV_EVENTS)[-1] == last
    assert entries(redis, SESSION_EVENTS)[-1] == last


def test_progress_writes_hash_and_streams(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)

    assert progress(redis, conv, step="encode", percent=42) == 1

    stored = load(redis)
    assert (stored.stage, stored.step, stored.percent) == (ProgressStage.CONVERTING, "encode", 42)
    expected = {
        "event": "progress",
        "conversion_id": "c1",
        "stage": "converting",
        "percent": "42",
        "step": "encode",
    }
    assert entries(redis, CONV_EVENTS)[-1] == expected
    assert entries(redis, SESSION_EVENTS)[-1] == expected


def test_progress_without_a_step_clears_it(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)
    progress(redis, conv, step="encode")

    progress(redis, conv, stage=ProgressStage.PACKAGING, step=None, percent=90)

    assert load(redis).step is None
    assert "step" not in entries(redis, CONV_EVENTS)[-1]


def _after_finish(redis: fakeredis.FakeRedis, conv: ConversionRecord) -> str:
    finish(redis, conv, ConversionStatus.FAILED, worker="w1")
    return "w1"


def _after_requeue(redis: fakeredis.FakeRedis, conv: ConversionRecord) -> str:
    requeue(redis, conv)
    return "w1"


def _other_worker(redis: fakeredis.FakeRedis, conv: ConversionRecord) -> str:  # noqa: ARG001
    return "w2"


@pytest.mark.parametrize("lose_lease", [_after_finish, _after_requeue, _other_worker])
def test_progress_after_finish_is_ignored(redis: fakeredis.FakeRedis, lose_lease) -> None:
    conv = running(redis)
    redis.rpush(keys.pending("fast", "o"), "c1")
    worker = lose_lease(redis, conv)
    before = redis.hgetall(keys.conv("c1"))
    length = (redis.xlen(CONV_EVENTS), redis.xlen(SESSION_EVENTS))

    assert progress(redis, conv, worker=worker, step="late", percent=77) == 0

    assert redis.hgetall(keys.conv("c1")) == before
    assert (redis.xlen(CONV_EVENTS), redis.xlen(SESSION_EVENTS)) == length


def test_session_stream_ttl_follows_session(redis: fakeredis.FakeRedis) -> None:
    store(redis, make_conv())

    start(redis, attempt=1)

    assert abs(redis.pttl(SESSION_EVENTS) - settings.session_ttl_seconds * 1000) <= 1000


def test_event_stream_is_capped(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)

    for i in range(1_200):
        progress(redis, conv, percent=i % 100)

    assert redis.xlen(CONV_EVENTS) <= EVENTS_MAXLEN + 100
    assert redis.xlen(SESSION_EVENTS) <= EVENTS_MAXLEN + 100


def test_succeed_emits_done(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis, reuse_key="k1")

    assert succeed(redis, conv) == 1

    expected = {
        "event": "done",
        "conversion_id": "c1",
        "status": "succeeded",
        "result_file": "r1",
    }
    assert entries(redis, CONV_EVENTS) == [expected]
    assert entries(redis, SESSION_EVENTS) == [expected]
    assert redis.get(keys.reuse("o", "k1")) == "c1"
    assert redis.hget(keys.conv("c1"), "percent") == "100"


def test_succeed_without_the_lease_emits_nothing(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)

    assert succeed(redis, conv, worker="w2") == 0

    assert (redis.xlen(CONV_EVENTS), redis.xlen(SESSION_EVENTS)) == (0, 0)


def test_finish_emits_done_with_errors(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)

    assert finish(redis, conv, ConversionStatus.FAILED) == 1

    (entry,) = entries(redis, CONV_EVENTS)
    assert entries(redis, SESSION_EVENTS) == [entry]
    assert (entry["event"], entry["conversion_id"], entry["status"]) == ("done", "c1", "failed")
    assert json.loads(entry["errors"]) == [{"code": "conversion_failed", "message": "Boom."}]


def test_finish_without_lease_emits_nothing(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis)

    assert finish(redis, conv, ConversionStatus.FAILED, worker="w2") == 0

    assert (redis.xlen(CONV_EVENTS), redis.xlen(SESSION_EVENTS)) == (0, 0)


def test_cancel_queued_emits_done_running_does_not(redis: fakeredis.FakeRedis) -> None:
    queued = make_conv()
    store(redis, queued)
    redis.rpush(keys.pending("fast", "o"), "c1")

    assert cancel(redis, queued) == "cancelled"

    expected = {"event": "done", "conversion_id": "c1", "status": "cancelled", "errors": "[]"}
    assert entries(redis, CONV_EVENTS) == [expected]
    assert entries(redis, SESSION_EVENTS) == [expected]

    redis.flushall()
    conv = running(redis)

    assert cancel(redis, conv) == "requested"

    assert (redis.xlen(CONV_EVENTS), redis.xlen(SESSION_EVENTS)) == (0, 0)


OWNER_INDEX = keys.convs_owner("o")
CREATED = NOW - 10 * TTL  # finished 10 x FILE_TTL after it was submitted


def late(redis: fakeredis.FakeRedis, conv: ConversionRecord) -> ConversionRecord:
    """Store `conv` as submitted at `CREATED`, indexed; a newer submit keeps the index alive."""
    store(redis, conv)
    redis.zadd(OWNER_INDEX, {conv.id: CREATED, "newer": NOW - TTL // 2})
    redis.pexpireat(OWNER_INDEX, NOW + TTL // 2)
    return conv


def assert_expires_from_finish(redis: fakeredis.FakeRedis) -> None:
    assert redis.hget(keys.conv("c1"), "expires_at") == str(NOW + TTL)
    assert redis.pexpiretime(keys.conv("c1")) == NOW + TTL
    assert redis.pexpiretime(OWNER_INDEX) >= NOW + TTL


def test_succeed_expires_from_finish(redis: fakeredis.FakeRedis) -> None:
    conv = late(redis, running(redis, created_at=CREATED, expires_at=CREATED + TTL))

    assert succeed(redis, conv) == 1

    assert_expires_from_finish(redis)


def test_succeed_with_a_reuse_key_expires_from_finish(redis: fakeredis.FakeRedis) -> None:
    conv = late(redis, running(redis, created_at=CREATED, expires_at=CREATED + TTL, reuse_key="k1"))

    assert succeed(redis, conv) == 1

    assert_expires_from_finish(redis)
    assert redis.pexpiretime(keys.reuse("o", "k1")) == NOW + TTL


def test_finish_expires_from_finish(redis: fakeredis.FakeRedis) -> None:
    conv = late(redis, running(redis, created_at=CREATED, expires_at=CREATED + TTL))

    assert finish(redis, conv, ConversionStatus.FAILED) == 1

    assert_expires_from_finish(redis)


def test_cancel_of_a_queued_conversion_expires_from_finish(redis: fakeredis.FakeRedis) -> None:
    conv = late(redis, make_conv(created_at=CREATED, expires_at=CREATED + TTL))

    assert cancel(redis, conv) == "cancelled"

    assert_expires_from_finish(redis)


def test_cancel_of_a_running_conversion_keeps_its_expiry(redis: fakeredis.FakeRedis) -> None:
    conv = late(redis, running(redis, created_at=CREATED, expires_at=NOW + 5 * TTL))

    assert cancel(redis, conv) == "requested"

    assert redis.hget(keys.conv("c1"), "expires_at") == str(NOW + 5 * TTL)
    assert redis.pexpiretime(keys.conv("c1")) == -1
    assert redis.pexpiretime(OWNER_INDEX) == NOW + TTL // 2


def test_finishing_never_shortens_the_owner_index(redis: fakeredis.FakeRedis) -> None:
    conv = late(redis, running(redis))
    redis.pexpireat(OWNER_INDEX, NOW + 5 * TTL)

    assert finish(redis, conv, ConversionStatus.FAILED) == 1

    assert redis.pexpiretime(OWNER_INDEX) == NOW + 5 * TTL


def test_finish_sets_expires_at_before_emitting(redis: fakeredis.FakeRedis) -> None:
    conv = late(redis, running(redis, created_at=CREATED, expires_at=CREATED + TTL))

    assert finish(redis, conv, ConversionStatus.FAILED) == 1

    assert redis.pexpiretime(CONV_EVENTS) == NOW + TTL


def test_finished_expiry_is_file_ttl_after_now() -> None:
    assert finished_expiry(NOW) == NOW + TTL


def _succeed_late(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis, created_at=CREATED, expires_at=CREATED + TTL)
    assert succeed(redis, conv) == 1


def _finish_late(redis: fakeredis.FakeRedis) -> None:
    conv = running(redis, created_at=CREATED, expires_at=CREATED + TTL)
    assert finish(redis, conv, ConversionStatus.FAILED) == 1


def _cancel_late(redis: fakeredis.FakeRedis) -> None:
    conv = make_conv(created_at=CREATED, expires_at=CREATED + TTL)
    store(redis, conv)
    assert cancel(redis, conv) == "cancelled"


@pytest.mark.parametrize("finish_late", [_succeed_late, _finish_late, _cancel_late])
def test_finishing_readds_the_conversion_to_an_expired_owner_index(
    redis: fakeredis.FakeRedis, finish_late
) -> None:
    assert not redis.exists(OWNER_INDEX)  # it expired with the submit-time expires_at

    finish_late(redis)

    assert redis.zscore(OWNER_INDEX, "c1") == CREATED
    assert redis.pexpiretime(OWNER_INDEX) == NOW + TTL


def test_cancel_of_a_running_conversion_leaves_an_expired_index_alone(
    redis: fakeredis.FakeRedis,
) -> None:
    conv = running(redis, created_at=CREATED, expires_at=CREATED + TTL)

    assert cancel(redis, conv) == "requested"

    assert not redis.exists(OWNER_INDEX)


ACTIVE = keys.convs_active("o")


def active(redis: fakeredis.FakeRedis, conv: ConversionRecord) -> ConversionRecord:
    """Count `conv` (and another conversion) as the session's active conversions."""
    redis.sadd(ACTIVE, conv.id, "other")
    return conv


@pytest.mark.parametrize("reuse_key", [None, "k1"])
def test_succeed_frees_the_active_slot(redis: fakeredis.FakeRedis, reuse_key: str | None) -> None:
    conv = active(redis, running(redis, reuse_key=reuse_key))

    assert succeed(redis, conv) == 1

    assert redis.smembers(ACTIVE) == {"other"}
    assert redis.zscore(OWNER_INDEX, "c1") is not None
    assert (redis.get(keys.reuse("o", "k1")) == "c1") is (reuse_key is not None)


def test_succeed_without_the_lease_keeps_the_active_slot(redis: fakeredis.FakeRedis) -> None:
    conv = active(redis, running(redis))

    assert succeed(redis, conv, worker="w2") == 0

    assert redis.smembers(ACTIVE) == {"c1", "other"}


def test_finish_frees_the_active_slot(redis: fakeredis.FakeRedis) -> None:
    conv = active(redis, running(redis))

    assert finish(redis, conv, ConversionStatus.FAILED) == 1

    assert redis.smembers(ACTIVE) == {"other"}


def test_cancel_of_a_queued_conversion_frees_the_active_slot(redis: fakeredis.FakeRedis) -> None:
    conv = make_conv()
    store(redis, conv)
    active(redis, conv)

    assert cancel(redis, conv) == "cancelled"

    assert redis.smembers(ACTIVE) == {"other"}


def test_cancel_of_a_running_conversion_keeps_the_active_slot(redis: fakeredis.FakeRedis) -> None:
    conv = active(redis, running(redis))

    assert cancel(redis, conv) == "requested"

    assert redis.smembers(ACTIVE) == {"c1", "other"}


def test_requeue_keeps_the_active_slot(redis: fakeredis.FakeRedis) -> None:
    conv = active(redis, running(redis))

    assert requeue(redis, conv) == 1

    assert redis.smembers(ACTIVE) == {"c1", "other"}


@pytest.mark.parametrize(("batch", "expected"), [("b1", "b1"), (None, None)])
def test_emit_tags_events_of_a_batch_item(
    redis: fakeredis.FakeRedis, batch: str | None, expected: str | None
) -> None:
    from convertly_core.infra.scripts import EMIT_FN

    store(redis, make_conv(batch=batch))
    script = EMIT_FN + "emit(KEYS[1], KEYS[2], KEYS[3], ARGV[1], {'event', 'progress'})"
    redis.eval(script, 3, keys.conv("c1"), keys.conv_events("c1"), keys.session_events("o"), "1000")
    for stream in (keys.conv_events("c1"), keys.session_events("o")):
        [fields] = entries(redis, stream)
        assert fields.get("batch_id") == expected


def unpacking_batch(**changes: object) -> BatchRecord:
    return zip_batch(**({"created_at": NOW, "targets": ["webp"]} | changes))


def store_batch(redis: fakeredis.FakeRedis, batch: BatchRecord) -> None:
    redis.hset(keys.batch(batch.id), items=flatten(batch.to_hash()))
    redis.sadd(keys.BATCHES_OPEN, batch.id)
    redis.sadd(keys.batches_open_owner(batch.owner), batch.id)
    redis.zadd(keys.batches_owner(batch.owner), {batch.id: batch.created_at})
    redis.sadd(keys.file_unpacking("zip1"), batch.id)


def held_item(batch: BatchRecord, source: str = "extracted") -> ConversionRecord:
    return make_conv(
        id="c1",
        source_file=source,
        target="webp",
        stage=ProgressStage.HELD,
        batch=batch.id,
        created_at=NOW,
        expires_at=NOW + TTL,
    )


def create_batch(
    redis: fakeredis.FakeRedis,
    batch: BatchRecord,
    *,
    source: str = "extracted",
    open_limit: int = 5,
    open_batches: tuple[str, ...] = (),
) -> int:
    item = held_item(batch, source)
    script_keys, argv = create_batch_args(
        batch,
        [item],
        [item.id],
        active_members=[],
        open_batches=list(open_batches),
        now=NOW,
        active_limit=5,
        open_limit=open_limit,
    )
    return int(redis.eval(CREATE_BATCH, len(script_keys), *script_keys, *argv))


def create_unpacked(redis: fakeredis.FakeRedis, batch: BatchRecord) -> int:
    item = held_item(batch)
    script_keys, argv = create_unpacked_args(
        batch, [item], [item.id], active_members=[], now=NOW, active_limit=5
    )
    return int(redis.eval(CREATE_UNPACKED, len(script_keys), *script_keys, *argv))


def file_batch(**changes: object) -> BatchRecord:
    return unpacking_batch(
        **({"status": BatchStatus.IN_PROGRESS, "source_archive": None} | changes)
    )


def test_create_batch_stores_a_file_batch_open_and_listed(redis: fakeredis.FakeRedis) -> None:
    take(redis, live_file("extracted"))

    outcome = create_batch(redis, file_batch())

    assert outcome == CreateBatchOutcome.CREATED
    assert redis.hget(keys.batch("b1"), "status") == "in_progress"
    assert redis.lrange(keys.batch_items("b1"), 0, -1) == ["c1"]
    assert redis.sismember(keys.file_pins("extracted"), "c1")
    assert redis.smembers(keys.batches_open_owner("o")) == {"b1"}
    assert redis.zscore(keys.batches_owner("o"), "b1") == NOW


def test_create_batch_refuses_a_gone_source(redis: fakeredis.FakeRedis) -> None:
    outcome = create_batch(redis, file_batch())

    assert outcome == CreateBatchOutcome.SOURCE_GONE
    assert not redis.exists(keys.batch("b1"))
    assert redis.keys("conv:*") == []


def test_create_batch_counts_an_unpacking_batch_as_open(redis: fakeredis.FakeRedis) -> None:
    take(redis, live_file("extracted"))
    store_batch(redis, unpacking_batch(id="zip-batch"))

    refused = create_batch(redis, file_batch(), open_limit=1, open_batches=("zip-batch",))

    assert refused == CreateBatchOutcome.TOO_MANY_OPEN
    assert redis.smembers(keys.batches_open_owner("o")) == {"zip-batch"}
    assert redis.keys("conv:*") == []


def test_create_unpacked_skips_a_started_batch(redis: fakeredis.FakeRedis) -> None:
    take(redis, live_file("extracted"))
    store_batch(redis, unpacking_batch(status=BatchStatus.IN_PROGRESS))

    outcome = create_unpacked(redis, unpacking_batch(status=BatchStatus.IN_PROGRESS))

    assert outcome == CreateBatchOutcome.NOT_UNPACKING == 2
    assert redis.keys("conv:*") == []
    assert redis.llen(keys.batch_items("b1")) == 0


def test_create_unpacked_turns_the_batch_in_progress(redis: fakeredis.FakeRedis) -> None:
    take(redis, live_file("extracted"))
    store_batch(redis, unpacking_batch())

    outcome = create_unpacked(redis, unpacking_batch(status=BatchStatus.IN_PROGRESS))

    assert outcome == CreateBatchOutcome.CREATED
    assert redis.hget(keys.batch("b1"), "status") == "in_progress"
    assert redis.lrange(keys.batch_items("b1"), 0, -1) == ["c1"]
    assert redis.hget(keys.conv("c1"), "batch") == "b1"
    assert redis.sismember(keys.file_pins("extracted"), "c1")


def test_create_unpacked_refuses_a_gone_file(redis: fakeredis.FakeRedis) -> None:
    store_batch(redis, unpacking_batch())

    outcome = create_unpacked(redis, unpacking_batch(status=BatchStatus.IN_PROGRESS))

    assert outcome == CreateBatchOutcome.SOURCE_GONE
    assert redis.hget(keys.batch("b1"), "status") == "unpacking"
    assert redis.smembers(keys.file_unpacking("zip1")) == {"b1"}


def test_create_unpacked_stops_keeping_the_zip(redis: fakeredis.FakeRedis) -> None:
    take(redis, live_file("extracted"))
    store_batch(redis, unpacking_batch())
    redis.sadd(keys.file_unpacking("zip1"), "another-batch")

    create_unpacked(redis, unpacking_batch(status=BatchStatus.IN_PROGRESS))

    assert redis.smembers(keys.file_unpacking("zip1")) == {"another-batch"}


def test_create_unpacked_refused_keeps_the_zip(redis: fakeredis.FakeRedis) -> None:
    take(redis, live_file("extracted"))
    store_batch(redis, unpacking_batch(status=BatchStatus.CANCELLED))

    create_unpacked(redis, unpacking_batch(status=BatchStatus.IN_PROGRESS))

    assert redis.smembers(keys.file_unpacking("zip1")) == {"b1"}


def test_create_unpacked_checks_no_limit(redis: fakeredis.FakeRedis) -> None:
    take(redis, live_file("extracted"))
    store_batch(redis, unpacking_batch())

    outcome = create_unpacked(redis, unpacking_batch(status=BatchStatus.IN_PROGRESS))

    assert outcome == CreateBatchOutcome.CREATED
    assert redis.smembers(keys.batches_open_owner("o")) == {"b1"}


def end_unpack(
    redis: fakeredis.FakeRedis,
    status: BatchStatus = BatchStatus.FAILED,
    error: BatchError | None = None,
) -> int:
    script_keys, argv = end_unpack_args(unpacking_batch(), status, error, now=NOW)
    return int(redis.eval(END_UNPACK, len(script_keys), *script_keys, *argv))


def test_end_unpack_fails_once_and_releases_the_zip_pin(redis: fakeredis.FakeRedis) -> None:
    store_batch(redis, unpacking_batch())
    redis.sadd(keys.file_unpacking("zip1"), "b2")
    error = BatchError(code=BatchErrorCode.ZIP_UNSAFE, message="bad zip")

    assert end_unpack(redis, BatchStatus.FAILED, error) == 1
    assert end_unpack(redis, BatchStatus.FAILED, error) == 0

    batch = BatchRecord.from_hash(
        "b1", {str(k): str(v) for k, v in redis.hgetall(keys.batch("b1")).items()}
    )
    assert batch.status == BatchStatus.FAILED
    assert batch.error == error
    assert batch.finished_at == NOW
    assert batch.expires_at == finished_expiry(NOW)
    assert redis.pexpiretime(keys.batch("b1")) == finished_expiry(NOW)
    assert redis.pexpiretime(keys.batches_owner("o")) == finished_expiry(NOW)
    assert redis.smembers(keys.file_unpacking("zip1")) == {"b2"}
    assert not redis.sismember(keys.BATCHES_OPEN, "b1")
    assert not redis.sismember(keys.batches_open_owner("o"), "b1")
    [done] = entries(redis, keys.batch_events("b1"))
    assert done == {"event": "done", "batch_id": "b1", "status": "failed"}
    [batch_done] = entries(redis, keys.session_events("o"))
    assert batch_done == {"event": "batch_done", "batch_id": "b1", "status": "failed"}


def test_end_unpack_cancels_without_an_error(redis: fakeredis.FakeRedis) -> None:
    store_batch(redis, unpacking_batch())

    assert end_unpack(redis, BatchStatus.CANCELLED) == 1

    assert redis.hget(keys.batch("b1"), "status") == "cancelled"
    assert redis.hget(keys.batch("b1"), "error") is None


def test_end_unpack_leaves_a_started_batch(redis: fakeredis.FakeRedis) -> None:
    store_batch(redis, unpacking_batch(status=BatchStatus.IN_PROGRESS))

    assert end_unpack(redis) == 0

    assert redis.hget(keys.batch("b1"), "status") == "in_progress"
    assert redis.sismember(keys.BATCHES_OPEN, "b1")
    assert entries(redis, keys.batch_events("b1")) == []


def take_upload(
    redis: fakeredis.FakeRedis, record: FileRecord, *, quota: int = 100, index: int = 0
) -> int:
    if not redis.exists(keys.batch("b1")):
        store_batch(redis, unpacking_batch())
    entry = record.model_copy(update={"batch": "b1"})
    script_keys, argv = take_upload_args(entry, index=index, quota=quota)
    return int(redis.eval(TAKE_UPLOAD, len(script_keys), *script_keys, *argv))


def test_take_upload_records_how_far_the_batch_extracted(redis: fakeredis.FakeRedis) -> None:
    assert take_upload(redis, live_file("f3"), index=3) == TakeUploadOutcome.TAKEN
    assert take_upload(redis, live_file("f1"), index=1) == TakeUploadOutcome.TAKEN

    assert redis.hget(keys.batch("b1"), "extracted") == "4"


def test_take_upload_refuses_once_the_batch_stopped_unpacking(redis: fakeredis.FakeRedis) -> None:
    store_batch(redis, unpacking_batch(status=BatchStatus.CANCELLED))

    assert take_upload(redis, live_file("f1"), index=0) == TakeUploadOutcome.NOT_UNPACKING == -2

    assert not redis.exists(keys.file("f1"))
    assert used(redis) == 0
    assert redis.hget(keys.batch("b1"), "extracted") == "0"
    assert redis.zscore(keys.BLOBS_ORPHAN, SHA) is not None


def test_take_upload_needs_the_batch_of_the_file() -> None:
    with pytest.raises(ValueError, match="batch"):
        take_upload_args(live_file("f1"), index=0, quota=100)


def test_take_upload_is_idempotent_and_charges_quota_once(redis: fakeredis.FakeRedis) -> None:
    record = live_file("f1", size=10)

    assert take_upload(redis, record) == 1
    assert take_upload(redis, record) == 0

    assert used(redis) == 10
    assert redis.hget(keys.blob(SHA), "refs") == "1"
    assert redis.hget(keys.file("f1"), "name") == "cat.png"


def test_take_upload_over_quota_is_refused(redis: fakeredis.FakeRedis) -> None:
    assert take_upload(redis, live_file("f1", size=60), quota=100) == 1

    refused = live_file("f2", size=60).model_copy(update={"sha256": "b" * 64})
    assert take_upload(redis, refused, quota=100) == -1

    assert not redis.exists(keys.file("f2"))
    assert used(redis) == 60
    assert redis.zscore(keys.BLOBS_ORPHAN, "b" * 64) == refused.created_at


def test_take_upload_over_quota_keeps_a_referenced_blob_off_the_orphan_list(
    redis: fakeredis.FakeRedis,
) -> None:
    assert take_upload(redis, live_file("f1", size=60), quota=100) == 1

    assert take_upload(redis, live_file("f2", size=60), quota=100) == -1

    assert redis.zscore(keys.BLOBS_ORPHAN, SHA) is None
