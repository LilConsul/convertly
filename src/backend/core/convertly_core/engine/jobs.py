"""A conversion as a queue message (`Job`) and the function that runs one (`run_job`).

Pure core: no queue or web imports. The scheduler builds a `Job`, the queue carries it as JSON, and
the worker calls `run_job`. Secrets (archive or PDF passwords) never go into a `Job`; the worker
fetches them separately and passes them to `run_job`, which merges them in only for the run.
"""

from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from convertly_core.engine.conversion import convert
from convertly_core.framework.cancel import cancel_scope

if TYPE_CHECKING:
    from collections.abc import Mapping

    from convertly_core.framework.cancel import CancelCheck
    from convertly_core.framework.models import ConversionResult
    from convertly_core.framework.progress import ProgressCallback

# 2 added `source_format`. Version 1 messages still run (their format is detected).
JOB_SCHEMA_VERSION: Final = 2
# taskiq task name: the API enqueues under it, the worker registers its task under it.
CONVERT_TASK: Final = "convertly.convert"
# taskiq task name of unpacking a batch's zip: the scheduler kicks it, the worker registers it.
UNPACK_TASK: Final = "convertly.unpack"


class Job(BaseModel):
    """One conversion to run, as it travels through the queue.

    Attributes:
        schema_version: Message format version; a worker rejects versions it does not know.
        conversion_id: The conversion this job belongs to.
        source: Input file, in storage shared by the API and the worker.
        source_format: Format of `source` as the API detected it on upload. A stored blob has no
            extension, so text formats (recognised by extension) cannot be detected from it.
            None (version 1 messages) detects it from the file.
        target: Target format name (validated when the job runs).
        options: Converter options, JSON values; validated by the converter when the job runs.
            Never holds secrets: pass those to `run_job(secrets=...)`.
        out_dir: Directory the result is written to. Owned by this job: reruns overwrite it.
        request_id: Id of the HTTP request that created the job, for tracing in logs.
        attempt: Which start of the conversion this is (1 = first). The worker runs it only
            when the conversion has had exactly ``attempt - 1`` starts, so a redelivered copy of
            an attempt that already ran is skipped.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    schema_version: Literal[1, 2] = JOB_SCHEMA_VERSION
    conversion_id: str = Field(min_length=1)
    source: Path
    source_format: str | None = None
    target: str = Field(min_length=1)
    options: dict[str, JsonValue] = Field(default_factory=dict, repr=False)
    out_dir: Path
    request_id: str | None = None
    attempt: int = Field(default=1, ge=1)


class UnpackJob(BaseModel):
    """A batch's zip to unpack, as it travels through the queue.

    Attributes:
        schema_version: Message format version; a worker rejects versions it does not know.
        batch_id: The batch (status `unpacking`) whose archive to unpack.
        request_id: Id of the HTTP request that created the batch, for tracing in logs.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    batch_id: str = Field(min_length=1)
    request_id: str | None = None


def run_job(
    job: Job,
    *,
    secrets: Mapping[str, str] | None = None,
    source_name: str | None = None,
    progress: ProgressCallback | None = None,
    cancelled: CancelCheck | None = None,
) -> ConversionResult:
    """Run `job` with the engine.

    Args:
        job: What to convert.
        source_name: Original file name for the main document in a media archive.
        secrets: Secret options (e.g. ``{"password": ...}``), merged over `job.options` for
            this run only; they are never stored on the job.
        progress: Receives progress reports; see `convert`.
        cancelled: Says whether the conversion was cancelled; polled while it runs (see
            `cancel_scope`). None never cancels.

    Returns:
        The result; its output lies in `job.out_dir`. An output left by an earlier attempt
        of the same job is replaced.

    Raises:
        ConversionCancelledError: `cancelled` returned True; nothing was placed in `out_dir`.
        ConvertlyError: Any conversion failure, as `convert` raises it.
    """
    with cancel_scope(cancelled):
        return convert(
            job.source,
            job.target,
            {**job.options, **(secrets or {})},
            out_dir=job.out_dir,
            source_format=job.source_format,
            source_name=source_name,
            overwrite=True,
            progress=progress,
        )
