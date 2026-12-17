"""Report a running conversion's progress to Redis, throttled.

The core calls the reporter synchronously in the converting thread; each admitted report is
written by the `PROGRESS` function on the worker's event loop. Progress is advisory: a failed
write is logged and dropped, never failing the conversion.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from convertly_core.infra.functions import call
from convertly_core.infra.records import ProgressStage
from convertly_core.infra.scripts import PROGRESS, progress_args

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Future

    from redis.asyncio import Redis

    from convertly_core.framework.progress import Progress
    from convertly_core.infra.records import ConversionRecord

logger = logging.getLogger(__name__)


def to_public(report: Progress) -> tuple[ProgressStage, str | None, int]:
    """Map a core report to the public ``(stage, step, percent)``."""
    match report.stage:
        case "start":
            return ProgressStage.CONVERTING, None, 0
        case "done":
            return ProgressStage.CONVERTING, None, 100
        case step:
            return ProgressStage.CONVERTING, step, round(report.fraction * 100)


@dataclass
class Throttle:
    """Admits a report on a stage or step change, else at most every `interval` seconds."""

    interval: float = 0.25
    min_step: int = 1
    _last: tuple[ProgressStage, str | None, int, float] | None = None

    def admit(self, stage: ProgressStage, step: str | None, percent: int, now: float) -> bool:
        """Whether to send this report; remembers it only when it returns True."""
        last = self._last
        if (
            last is not None
            and (last[0], last[1]) == (stage, step)
            and (now - last[3] < self.interval or abs(percent - last[2]) < self.min_step)
        ):
            return False
        self._last = (stage, step, percent, now)
        return True


class ProgressReporter:
    """A core progress callback that writes throttled reports for one conversion."""

    def __init__(
        self,
        redis: Redis,
        conv: ConversionRecord,
        worker_id: str,
        loop: asyncio.AbstractEventLoop,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._redis = redis
        self._conv = conv
        self._worker_id = worker_id
        self._loop = loop
        self._clock = clock
        self._throttle = Throttle()
        # START already wrote (converting, 0 %): the core's own "start" report would only repeat it.
        self._throttle.admit(ProgressStage.CONVERTING, None, 0, clock())
        self._pending: list[Future[None]] = []

    def __call__(self, report: Progress) -> None:
        """Thread side: queue the write of `report` on the loop unless throttled."""
        stage, step, percent = to_public(report)
        if not self._throttle.admit(stage, step, percent, self._clock()):
            return
        self._pending = [f for f in self._pending if not f.done()]
        self._pending.append(
            asyncio.run_coroutine_threadsafe(self._write(stage, step, percent), self._loop)
        )

    async def packaging(self) -> None:
        """Report the packaging stage (not throttled)."""
        await self._write(ProgressStage.PACKAGING, None, 100)

    async def flush(self) -> None:
        """Wait for every write queued so far."""
        pending, self._pending = self._pending, []
        await asyncio.gather(*(asyncio.wrap_future(f) for f in pending))

    async def _write(self, stage: ProgressStage, step: str | None, percent: int) -> None:
        try:
            script_keys, argv = progress_args(
                self._conv, worker=self._worker_id, stage=stage, step=step, percent=percent
            )
            await call(self._redis, PROGRESS, script_keys, argv)
        except Exception:  # progress is advisory: nothing in a write may fail the conversion
            logger.warning(f"Could not write progress of {self._conv.id}", exc_info=True)
