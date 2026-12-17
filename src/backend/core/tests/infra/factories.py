"""Records the tests of every service build: one place for a zip batch's defaults."""

from convertly_core.infra.records import BatchRecord, BatchStatus


def zip_batch(**changes: object) -> BatchRecord:
    """Batch ``b1`` of owner ``o``, still ``unpacking`` zip ``zip1`` into jpg; `changes` override."""
    fields: dict[str, object] = {
        "id": "b1",
        "owner": "o",
        "status": BatchStatus.UNPACKING,
        "created_at": 1_000,
        "source_archive": "zip1",
        "targets": ["jpg"],
    }
    return BatchRecord.model_validate(fields | changes)
