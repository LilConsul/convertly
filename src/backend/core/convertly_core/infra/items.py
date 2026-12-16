"""Building a conversion record: its queue, its reuse key, its stage. Shared by the API and worker."""

import json
import uuid
from typing import TYPE_CHECKING, Final

from convertly_core import __version__
from convertly_core.errors import MissingToolError
from convertly_core.infra import keys
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    ProgressStage,
    reuse_key,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from pydantic import JsonValue
    from redis.asyncio import Redis

    from convertly_core.engine.conversion import CheckedConversion
    from convertly_core.infra.records import FileRecord

SCAN_COUNT: Final = 1000

type Capabilities = dict[str, set[str] | None]
"""Queue -> the converters its live workers can run, or None when that is unknown.

A queue missing from the map has no live worker. None means a live worker on it publishes no
``converters`` (an older one during a rollout), so it may run anything.
"""


async def worker_converters(redis: Redis) -> Capabilities:
    """What the live workers of each queue can run (``worker:{id}.converters``).

    A worker without a readable field is unknown, not "capable of nothing": its queue becomes
    None, whatever its other workers publish. Redis errors propagate: the caller answers
    ``503``.
    """
    capable: Capabilities = {}
    # SCAN walks the whole keyspace; a large COUNT keeps this to a few round trips.
    async for key in redis.scan_iter(match=keys.WORKER_PATTERN, count=SCAN_COUNT):
        queue, raw = await redis.hmget(key, ["queue", "converters"])
        if queue is None:  # expired since SCAN
            continue
        listed = _converter_names(raw)
        known = capable.setdefault(str(queue), set())
        if listed is None or known is None:
            capable[str(queue)] = None
        else:
            known.update(listed)
    return capable


def _converter_names(raw: str | bytes | None) -> list[str] | None:
    """The names in a ``converters`` field; None when it is missing or unreadable."""
    if raw is None:
        return None
    try:
        listed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(listed, list):
        return None
    return [name for name in listed if isinstance(name, str)]


def choose_queue(checked: CheckedConversion, size: int, capable: Capabilities) -> str:
    """The queue to run on: one whose live workers have the converter, else one that may.

    The preferred queue is `slow` for a slow converter or an input of `slow_queue_min_size`
    bytes or more, else `fast`. A queue whose live workers list the converter wins, the
    preferred one first. Otherwise the job waits on a queue whose workers are unknown (none
    live, as while they restart, or an older worker that lists nothing), the preferred one
    first, so a deploy never turns a submit into an error.

    Raises:
        MissingToolError: Every queue has live workers that list their converters and none
            lists this one (the API answers ``501 missing_tool``).
    """
    slow = checked.queue == "slow" or size >= settings.slow_queue_min_size
    order = ("slow", "fast") if slow else ("fast", "slow")
    for queue in order:
        known = capable.get(queue)
        if known is not None and checked.converter in known:
            return queue
    for queue in order:
        if capable.get(queue) is None:
            return queue
    raise MissingToolError(f"No worker can run {checked.converter} right now.")


def build_item(  # noqa: PLR0913 - keyword-only: the context of the item
    source: FileRecord,
    checked: CheckedConversion,
    options: dict[str, JsonValue],
    *,
    owner: str,
    now: int,
    capable: Capabilities,
    request_id: str | None,
    batch: str | None = None,
) -> ConversionRecord:
    """The conversion of `source` to `checked.target`, ready to store; nothing is stored.

    It is ``HELD`` when it belongs to a `batch` (the scheduler releases it), else ``QUEUED``.

    Raises:
        MissingToolError: No worker can run the converter (see `choose_queue`).
    """
    return ConversionRecord(
        id=uuid.uuid4().hex,
        owner=owner,
        source_file=source.id,
        source_format=source.format,
        target=checked.target,
        converter=checked.converter,
        options=options,
        status=ConversionStatus.NOT_STARTED,
        stage=ProgressStage.QUEUED if batch is None else ProgressStage.HELD,
        queue=choose_queue(checked, source.size, capable),
        created_at=now,
        expires_at=now + settings.file_ttl_seconds * 1000,
        request_id=request_id,
        reuse_key=reuse_key(
            sha256=source.sha256,
            target=checked.target,
            options=options,
            converter=checked.converter,
            version=__version__,
        ),
        batch=batch,
    )


def entry_file_id(batch_id: str, index: int) -> str:
    """The id of the file extracted from entry `index` of a batch's zip (32 hex characters).

    Derived, so a worker that starts again names the same files and the API can find them.
    """
    return uuid.uuid5(uuid.NAMESPACE_URL, f"convertly:{batch_id}:{index}").hex
