"""The ``GET /queue`` answer."""

from typing import TYPE_CHECKING, Self

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from convertly_core.infra.queues import QueueState


def _seconds(ms: float | None) -> float | None:
    return None if ms is None else round(ms / 1000, 3)


class QueueStateOut(BaseModel):
    """One queue as it is now."""

    name: str = Field(description='The queue, "fast" or "slow".', examples=["fast"])
    waiting: int = Field(description="Jobs waiting for a worker.", ge=0, examples=[12])
    running: int = Field(description="Jobs the live workers run now.", ge=0, examples=[2])
    workers: int = Field(description="Live workers serving this queue.", ge=0, examples=[1])
    slots: int = Field(description="Jobs the live workers can run at once.", ge=0, examples=[2])
    average_wait_seconds: float | None = Field(
        description="Recent average time a job waited before it started; null before any.",
        ge=0,
        examples=[3.2],
    )
    average_run_seconds: float | None = Field(
        description="Recent average run time of a job; null before any.", ge=0, examples=[1.4]
    )
    estimated_wait_seconds: float | None = Field(
        description="About how long a job submitted now waits before it starts; null when "
        "no worker serves the queue or no job ran yet.",
        ge=0,
        examples=[8.4],
    )

    @classmethod
    def of(cls, state: QueueState) -> Self:
        return cls(
            name=state.name,
            waiting=state.waiting,
            running=state.running,
            workers=state.workers,
            slots=state.capacity,
            average_wait_seconds=_seconds(state.average_wait_ms),
            average_run_seconds=_seconds(state.average_run_ms),
            estimated_wait_seconds=_seconds(state.estimated_wait_ms),
        )


class QueuesOut(BaseModel):
    """Every queue, `fast` first."""

    queues: list[QueueStateOut]
