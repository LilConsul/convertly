"""Turn what Redis holds into Prometheus metric families, rendered fresh on every scrape.

The counters and histograms are written by the services that see the events (in the Redis
functions, `convertly_core.infra.metrics`); the gauges are read now. Every API process reads the
same Redis, so every process answers the same numbers: no `prometheus_client` multiprocess mode.
A field that does not parse (a label count or a number that is off) is skipped, never a 500.
"""

import asyncio
import logging
from typing import TYPE_CHECKING, Final, override

from prometheus_client import CollectorRegistry
from prometheus_client.core import (
    CounterMetricFamily,
    GaugeMetricFamily,
    HistogramMetricFamily,
)
from prometheus_client.exposition import choose_encoder
from prometheus_client.registry import Collector
from prometheus_client.utils import floatToGoString
from redis.exceptions import RedisError

from convertly_api.metrics import repository
from convertly_core import __version__
from convertly_core.infra.metrics import (
    INF,
    RUN_BUCKETS_MS,
    SUM,
    WAIT_BUCKETS_MS,
    MetricName,
    split_field,
)
from convertly_core.settings import settings

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from prometheus_client.metrics_core import Metric
    from redis.asyncio import Redis

    from convertly_api.metrics.repository import MetricsSnapshot
    from convertly_core.infra.storage import Storage

logger = logging.getLogger(__name__)

PREFIX: Final = "convertly"

# Counters: (hash, metric name without `_total`, help, label names).
COUNTERS: Final = (
    (
        MetricName.CONVERSIONS,
        "conversions",
        "Conversions finished, by converter, queue and final status.",
        ("converter", "queue", "status"),
    ),
    (
        MetricName.FAILURES,
        "conversion_failures",
        "Errors of failed conversions, by converter and error code.",
        ("converter", "code"),
    ),
    (
        MetricName.RETRIES,
        "conversion_retries",
        "Conversions put back on their queue for another attempt.",
        ("converter", "queue"),
    ),
    (
        MetricName.DISPATCHED,
        "dispatched",
        "Jobs the scheduler handed to a queue's workers.",
        ("queue",),
    ),
)

# Histograms: (hash, metric name, help, label names, bucket bounds in ms).
HISTOGRAMS: Final = (
    (
        MetricName.WAIT,
        "conversion_wait_seconds",
        "Time a conversion waited before its first attempt started.",
        ("converter", "queue"),
        WAIT_BUCKETS_MS,
    ),
    (
        MetricName.RUN,
        "conversion_run_seconds",
        "Run time of a conversion's last attempt, by final status.",
        ("converter", "queue", "status"),
        RUN_BUCKETS_MS,
    ),
)


def _name(name: str) -> str:
    return f"{PREFIX}_{name}"


def _int(value: str) -> int | None:
    try:
        return int(value)
    except ValueError:
        return None


def _counter(fields: dict[str, str], name: str, doc: str, labels: Sequence[str]) -> Metric:
    family = CounterMetricFamily(_name(name), doc, labels=list(labels))
    for key, value in sorted(fields.items()):
        values, number = split_field(key), _int(value)
        if len(values) == len(labels) and number is not None:
            family.add_metric(values, number)
    return family


def _histogram(
    fields: dict[str, str],
    name: str,
    doc: str,
    labels: Sequence[str],
    bounds: Sequence[int],
) -> Metric:
    """Cumulative buckets in seconds from non-cumulative bucket counts in ms."""
    series: dict[tuple[str, ...], dict[str, int]] = {}
    for key, value in fields.items():
        *values, bucket = split_field(key)
        number = _int(value)
        if len(values) == len(labels) and number is not None:
            series.setdefault(tuple(values), {})[bucket] = number
    family = HistogramMetricFamily(_name(name), doc, labels=list(labels))
    for values, counts in sorted(series.items()):
        total = 0
        buckets: list[tuple[str, float]] = []
        for bound in bounds:
            total += counts.get(str(bound), 0)
            buckets.append((floatToGoString(bound / 1000), total))
        buckets.append(("+Inf", total + counts.get(INF, 0)))
        family.add_metric(list(values), buckets, counts.get(SUM, 0) / 1000)
    return family


def _batches(fields: dict[str, str]) -> Iterator[Metric]:
    created = CounterMetricFamily(
        _name("batches_created"), "Batches submitted, by kind.", labels=["kind"]
    )
    finished = CounterMetricFamily(
        _name("batches_finished"), "Batches finished, by final status.", labels=["status"]
    )
    families = {"created": created, "finished": finished}
    for key, value in sorted(fields.items()):
        parts, number = split_field(key), _int(value)
        if len(parts) == 2 and parts[0] in families and number is not None:  # noqa: PLR2004
            families[parts[0]].add_metric([parts[1]], number)
    yield created
    yield finished


def _gauge(name: str, doc: str, labels: Sequence[str] = ()) -> GaugeMetricFamily:
    return GaugeMetricFamily(_name(name), doc, labels=list(labels))


def _queue_gauges(snapshot: MetricsSnapshot) -> Iterator[Metric]:
    per_queue = (
        ("queue_waiting", "Jobs waiting in the sessions' pending lists.", lambda q: q.waiting),
        ("queue_in_flight", "Jobs handed to the workers, not finished.", lambda q: q.in_flight),
        ("queue_running", "Jobs the live workers run now.", lambda q: q.running),
        ("workers", "Live workers.", lambda q: q.workers),
        ("worker_slots", "Jobs the live workers can run at once.", lambda q: q.capacity),
    )
    for name, doc, value in per_queue:
        family = _gauge(name, doc, ["queue"])
        for queue in snapshot.queues:
            family.add_metric([queue.name], value(queue))
        yield family
    optional = (
        ("queue_average_wait_seconds", "Recent average wait.", lambda q: q.average_wait_ms),
        ("queue_average_run_seconds", "Recent average run time.", lambda q: q.average_run_ms),
        (
            "queue_estimated_wait_seconds",
            "Estimated wait of a job submitted now.",
            lambda q: q.estimated_wait_ms,
        ),
    )
    for name, doc, value in optional:
        family = _gauge(name, doc, ["queue"])
        for queue in snapshot.queues:
            ms = value(queue)
            if ms is not None:
                family.add_metric([queue.name], ms / 1000)
        yield family


def _snapshot_metrics(snapshot: MetricsSnapshot) -> Iterator[Metric]:
    for metric, name, doc, labels in COUNTERS:
        yield _counter(snapshot.hashes.get(metric, {}), name, doc, labels)
    for metric, name, doc, labels, bounds in HISTOGRAMS:
        yield _histogram(snapshot.hashes.get(metric, {}), name, doc, labels, bounds)
    yield from _batches(snapshot.hashes.get(MetricName.BATCHES, {}))
    yield from _queue_gauges(snapshot)
    open_batches = _gauge("batches_open", "Batches not finished yet.")
    open_batches.add_metric([], snapshot.batches_open)
    yield open_batches
    running = _gauge("conversions_running", "Conversions in progress.")
    running.add_metric([], snapshot.running)
    yield running
    leader = _gauge("scheduler_leader", "1 while a scheduler holds its lock.")
    leader.add_metric([], int(snapshot.leader))
    yield leader


class MetricsCollector(Collector):
    """One scrape's metrics: `snapshot` is None when Redis did not answer."""

    def __init__(self, snapshot: MetricsSnapshot | None, free_bytes: int | None) -> None:
        self.snapshot = snapshot
        self.free_bytes = free_bytes

    @override
    def collect(self) -> Iterator[Metric]:
        up = _gauge("redis_up", "1 when Redis answered this scrape.")
        up.add_metric([], int(self.snapshot is not None))
        yield up
        info = _gauge("build_info", "The running version.", ["version"])
        info.add_metric([__version__], 1)
        yield info
        minimum = _gauge("storage_min_free_bytes", "MIN_FREE_SPACE: uploads stop below it.")
        minimum.add_metric([], settings.min_free_space)
        yield minimum
        if self.free_bytes is not None:
            free = _gauge("storage_free_bytes", "Free bytes on the storage volume.")
            free.add_metric([], self.free_bytes)
            yield free
        if self.snapshot is not None:
            yield from _snapshot_metrics(self.snapshot)


async def _snapshot(redis: Redis) -> MetricsSnapshot | None:
    try:
        return await repository.read_snapshot(redis)
    except RedisError, OSError:
        logger.warning("Metrics scrape without Redis: it did not answer")
        return None


def _free_bytes(storage: Storage) -> int | None:
    try:
        return storage.free_space()
    except OSError:
        return None


async def render(redis: Redis, storage: Storage, accept: str | None) -> tuple[bytes, str]:
    """The exposition body and its content type, OpenMetrics when `accept` asks for it."""
    collector = MetricsCollector(
        await _snapshot(redis), await asyncio.to_thread(_free_bytes, storage)
    )
    registry = CollectorRegistry(auto_describe=False)
    registry.register(collector)
    encoder, content_type = choose_encoder(accept or "")
    return encoder(registry), content_type
