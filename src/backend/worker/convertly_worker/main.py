"""``convertly-worker``: run the taskiq worker on the queue `WORKER_QUEUE` names."""

from taskiq.acks import AcknowledgeType
from taskiq.cli.common_args import LogLevel
from taskiq.cli.worker.args import WorkerArgs
from taskiq.cli.worker.run import run_worker

from convertly_core.infra.logs import LOG_FORMAT, install_request_id
from convertly_core.settings import settings


def run() -> int | None:
    """Start one worker process that acknowledges a job only once it has run.

    On SIGTERM it takes no new jobs and waits up to `WORKER_SHUTDOWN_SECONDS` for running ones.
    """
    install_request_id()
    return run_worker(
        WorkerArgs(
            broker="convertly_worker.app:broker",
            modules=[],
            workers=1,
            max_async_tasks=settings.worker_concurrency,
            ack_type=AcknowledgeType.WHEN_EXECUTED,
            wait_tasks_timeout=settings.worker_shutdown_seconds,
            log_level=LogLevel[settings.log_level],
            log_format=LOG_FORMAT,
        )
    )
