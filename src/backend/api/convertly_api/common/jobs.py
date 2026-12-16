"""Kick-only broker for the unpack task: start it in the app lifespan, kick via `kick_unpack`.

The API never consumes jobs; it only enqueues them. This module builds a `RedisStreamBroker`
for kick-only use on `queue:fast`, started in the app lifespan as `app.state.unpack_broker`.
"""

from typing import TYPE_CHECKING

from taskiq.exceptions import SendTaskError  # noqa: F401 - re-exported for callers
from taskiq.kicker import AsyncKicker
from taskiq_redis import RedisStreamBroker

from convertly_core.engine.jobs import UNPACK_TASK, UnpackJob
from convertly_core.infra import keys

if TYPE_CHECKING:
    from convertly_core.settings import Settings


def make_unpack_broker(config: Settings) -> RedisStreamBroker:
    """A kick-only `RedisStreamBroker` on `queue:fast`; call `.startup()` before first use."""
    return RedisStreamBroker(
        config.redis_url,
        queue_name=keys.queue_stream("fast"),
        maxlen=config.queue_maxlen,
    )


async def kick_unpack(broker: RedisStreamBroker, job: UnpackJob) -> None:
    """Kick `job` onto `queue:fast`.

    Raises:
        SendTaskError: taskiq could not enqueue the job (wraps any broker error).
    """
    await AsyncKicker(task_name=UNPACK_TASK, broker=broker, labels={}).kiq(
        job.model_dump(mode="json")
    )
