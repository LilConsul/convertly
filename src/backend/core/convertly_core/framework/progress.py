"""Progress reporting: what a conversion tells its caller while it runs.

The engine and converters emit `Progress` values to a `ProgressCallback` the caller passes in.
Core reports every step; throttling (e.g. before writing to Redis) is the caller's job.
Progress is advisory: a callback that raises is logged and never fails the conversion.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Progress:
    """One progress report.

    Attributes:
        fraction: How much of the conversion is done, from 0.0 to 1.0.
        stage: Short machine-friendly name of the current step, e.g. "encode".
    """

    fraction: float
    stage: str

    def __post_init__(self) -> None:
        if not 0.0 <= self.fraction <= 1.0:
            raise ValueError(f"progress fraction must be within 0..1, got {self.fraction}")


# Receives progress reports. Called synchronously, in the converting thread.
type ProgressCallback = Callable[[Progress], None]


def guarded(callback: ProgressCallback) -> ProgressCallback:
    """Wrap `callback` so an error in it is logged instead of failing the conversion.

    Args:
        callback: The caller's progress callback, e.g. one that writes to Redis.

    Returns:
        A callback that passes every report on and swallows what `callback` raises.
    """

    def report(progress: Progress) -> None:
        try:
            callback(progress)
        except Exception:  # the caller's code: progress must never fail a conversion
            logger.warning(f"Progress callback failed at {progress.stage!r}", exc_info=True)

    return report
