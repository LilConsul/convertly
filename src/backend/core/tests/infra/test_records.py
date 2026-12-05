import pytest

from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    FileRecord,
    RecordError,
    now_ms,
)

FILE = FileRecord(
    id="f1",
    owner="o",
    name="cat.png",
    size=10,
    format="png",
    sha256="a" * 64,
    created_at=1_000,
    expires_at=2_000,
    kind="upload",
)

CONV = ConversionRecord(
    id="c1",
    owner="o",
    source_file="f1",
    source_format="png",
    target="jpg",
    converter="image",
    options={"quality": 80},
    status=ConversionStatus.NOT_STARTED,
    queue="fast",
    created_at=1_000,
    expires_at=2_000,
)


def test_file_record_round_trips_through_a_redis_hash():
    fields = FILE.to_hash()

    assert all(isinstance(v, str) for v in fields.values())
    assert FileRecord.from_hash("f1", fields) == FILE


def test_conversion_record_round_trips_through_a_redis_hash():
    done = CONV.model_copy(
        update={
            "status": ConversionStatus.FAILED,
            "errors": [{"code": "invalid_input", "message": "Bad file."}],
            "started_at": 1_100,
            "finished_at": 1_200,
            "stage": "done",
            "percent": 100,
            "result_file": "f2",
            "request_id": "r",
        }
    )

    assert ConversionRecord.from_hash("c1", done.to_hash()) == done


def test_optional_fields_are_left_out_of_the_hash():
    fields = CONV.to_hash()

    assert "started_at" not in fields
    assert "result_file" not in fields


def test_finished_statuses():
    assert ConversionStatus.SUCCEEDED.finished
    assert ConversionStatus.FAILED.finished
    assert ConversionStatus.CANCELLED.finished
    assert not ConversionStatus.IN_PROGRESS.finished
    assert not ConversionStatus.NOT_STARTED.finished


def test_broken_hash_is_a_record_error():
    with pytest.raises(RecordError):
        FileRecord.from_hash("f1", {"owner": "o"})


def test_expired():
    assert FILE.expired(now=2_000)
    assert not FILE.expired(now=1_999)


def test_now_ms_is_epoch_milliseconds():
    assert now_ms() > 1_700_000_000_000
