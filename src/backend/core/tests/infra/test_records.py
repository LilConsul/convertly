from typing import TYPE_CHECKING

import pytest

from convertly_core.framework import FidelityReport, WebpReport
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    FileRecord,
    ProgressStage,
    RecordError,
    now_ms,
    reuse_key,
)

if TYPE_CHECKING:
    from pydantic import JsonValue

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
            "stage": ProgressStage.PACKAGING,
            "step": "zip",
            "percent": 100,
            "result_file": "f2",
            "request_id": "r",
        }
    )

    assert ConversionRecord.from_hash("c1", done.to_hash()) == done


@pytest.mark.parametrize(
    "report",
    [
        WebpReport(original_size=1_000, new_size=400, mode="lossless", ssim=1.0),
        FidelityReport(
            text_match=0.96,
            structure={"tables": {"source": 2, "result": 1}},
            order_ok=True,
            warnings=["x"],
        ),
    ],
    ids=["webp", "fidelity"],
)
def test_record_decodes_report(report):
    done = CONV.model_copy(update={"status": ConversionStatus.SUCCEEDED, "report": report})

    fields = done.to_hash()

    assert isinstance(fields["report"], str)
    decoded = ConversionRecord.from_hash("c1", fields)
    assert decoded.report == report
    assert decoded == done


def test_optional_fields_are_left_out_of_the_hash():
    fields = CONV.to_hash()

    assert "started_at" not in fields
    assert "result_file" not in fields
    assert "report" not in fields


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


def _reuse_key(
    *,
    sha256: str = "a" * 64,
    target: str = "jpg",
    options: dict[str, JsonValue] | None = None,
    converter: str = "image",
    version: str = "1.0.0",
) -> str:
    chosen = {"quality": 80, "size": [1, 2]} if options is None else options
    return reuse_key(
        sha256=sha256, target=target, options=chosen, converter=converter, version=version
    )


def test_reuse_key_ignores_option_order():
    first = _reuse_key(options={"quality": 80, "progressive": True})
    second = _reuse_key(options={"progressive": True, "quality": 80})

    assert first == second
    assert len(first) == 64


def test_reuse_key_changes_with_the_version():
    assert _reuse_key(version="1.0.0") != _reuse_key(version="1.0.1")


@pytest.mark.parametrize(
    "changes",
    [{"sha256": "b" * 64}, {"target": "png"}, {"options": {}}, {"converter": "other"}],
)
def test_reuse_key_changes_with_every_part(changes):
    assert _reuse_key(**changes) != _reuse_key()


def test_batch_record_round_trips_with_its_summary():
    from convertly_core.infra.records import BatchRecord, BatchStatus, BatchSummary

    summary = BatchSummary(
        total=3, held=1, queued=1, running=0, succeeded=1, failed=0, cancelled=0, percent=33
    )
    record = BatchRecord(
        id="b1", owner="o", status=BatchStatus.IN_PROGRESS, created_at=1, summary=summary
    )
    assert BatchRecord.from_hash("b1", record.to_hash()) == record


def test_batch_status_finished():
    from convertly_core.infra.records import BatchStatus

    assert not BatchStatus.IN_PROGRESS.finished
    assert BatchStatus.PARTIALLY_SUCCEEDED.finished
    assert BatchStatus.CANCELLED.finished


def test_conversion_record_keeps_its_batch_and_held_stage():
    record = ConversionRecord(
        id="c1",
        owner="o",
        source_file="f1",
        source_format="png",
        target="jpg",
        converter="image",
        status=ConversionStatus.NOT_STARTED,
        queue="fast",
        created_at=1,
        expires_at=2,
        stage=ProgressStage.HELD,
        batch="b1",
    )
    back = ConversionRecord.from_hash("c1", record.to_hash())
    assert back.batch == "b1"
    assert back.stage is ProgressStage.HELD


def test_batch_record_round_trips_zip_fields():
    from convertly_core.infra.records import BatchRecord, BatchStatus

    record = BatchRecord(
        id="b1",
        owner="o",
        status=BatchStatus.UNPACKING,
        created_at=1,
        source_archive="z1",
        targets=["webp"],
        options={"quality": 80},
        unpack_errors=[{"entry": "a/b.txt", "code": "unknown_format", "message": "m"}],
        error={"code": "zip_unsafe", "message": "m"},
        extracted=3,
    )
    assert BatchRecord.from_hash("b1", record.to_hash()) == record


def test_file_record_batch_is_optional():
    fields = {k: v for k, v in FILE.to_hash().items() if k != "batch"}
    assert FileRecord.from_hash("f1", fields).batch is None
