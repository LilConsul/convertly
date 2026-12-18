"""The metrics the services keep in Redis, for the API's ``/metrics`` and ``/v1/queue``.

Each metric is one hash, ``metrics:{name}``, written inside the Redis functions that change the
state it counts (so a metric changes exactly when the state does) and read by the API at scrape
time. A field joins its label values with ``|`` (they are converter names, queues, statuses and
error codes: snake_case, never ``|``). A histogram's fields end in the bucket's upper bound in
milliseconds, ``inf`` or ``sum`` (milliseconds); its buckets are not cumulative. ``metrics:queue``
holds each queue's moving average wait and run time (``{queue}|wait_ms``, ``{queue}|run_ms``).

Pure strings: no Redis import. The buckets reach Lua in the argument tree (`metrics_node`), so
the writers and the reader never disagree.
"""

from enum import StrEnum
from typing import Final

from convertly_core.infra import keys
from convertly_core.infra.functions.common import Key

SEPARATOR: Final = "|"
INF: Final = "inf"
SUM: Final = "sum"

# Upper bounds of the histogram buckets, in milliseconds.
WAIT_BUCKETS_MS: Final = (
    100, 500, 1_000, 2_500, 5_000, 10_000, 30_000, 60_000, 120_000, 300_000, 600_000,
    1_800_000, 3_600_000,
)  # fmt: skip
RUN_BUCKETS_MS: Final = (
    100, 250, 500, 1_000, 2_500, 5_000, 10_000, 30_000, 60_000, 120_000, 300_000, 600_000,
    900_000,
)  # fmt: skip

# Weight of a new sample in a queue's moving average: ``avg += EWMA_WEIGHT * (sample - avg)``.
EWMA_WEIGHT: Final = 0.2


class MetricName(StrEnum):
    """Every ``metrics:{name}`` hash."""

    CONVERSIONS = "conversions"  # {converter}|{queue}|{status}: finished conversions
    FAILURES = "failures"  # {converter}|{code}: errors of failed conversions
    RETRIES = "retries"  # {converter}|{queue}: requeues
    WAIT = "wait"  # {converter}|{queue}|{bucket}: wait before the first start (histogram)
    RUN = "run"  # {converter}|{queue}|{status}|{bucket}: the last attempt's run (histogram)
    QUEUE = "queue"  # {queue}|wait_ms, {queue}|run_ms: moving averages
    BATCHES = "batches"  # created|{kind}, finished|{status}
    DISPATCHED = "dispatched"  # {queue}: jobs the scheduler kicked into the stream


def field(*labels: str) -> str:
    """A hash field from label values (and a histogram's bucket)."""
    return SEPARATOR.join(labels)


def split_field(name: str) -> list[str]:
    """The label values (and bucket) of a hash field."""
    return name.split(SEPARATOR)


def metrics_node() -> dict[str, object]:
    """The ``metrics`` node of a function's argument tree: every hash, the buckets, the weight."""
    return {
        **{name.value: Key(keys.metrics(name.value)) for name in MetricName},
        "wait_buckets": [str(b) for b in WAIT_BUCKETS_MS],
        "run_buckets": [str(b) for b in RUN_BUCKETS_MS],
        "weight": str(EWMA_WEIGHT),
    }
