"""GET /metrics: Prometheus text rendered from the metrics:* hashes and live gauges."""

import asyncio
import json
import logging
from http import HTTPStatus

import pytest
from prometheus_client.parser import text_string_to_metric_families

from convertly_api.common.logfilter import DropProbes
from convertly_core.infra import keys


def seed(redis):
    async def scenario():
        await redis.hset(
            keys.metrics("conversions"),
            mapping={"pillow|fast|succeeded": "3", "pillow|fast|failed": "1", "broken": "9"},
        )
        await redis.hset(keys.metrics("failures"), "pillow|timeout", "1")
        await redis.hset(
            keys.metrics("run"),
            mapping={
                "pillow|fast|succeeded|500": "2",
                "pillow|fast|succeeded|1000": "1",
                "pillow|fast|succeeded|inf": "1",
                "pillow|fast|succeeded|sum": "1200000",
            },
        )
        await redis.hset(
            keys.metrics("batches"), mapping={"created|zip": "2", "finished|succeeded": "1"}
        )
        await redis.hset(
            keys.metrics("queue"), mapping={"fast|run_ms": "2000", "fast|wait_ms": "100"}
        )
        await redis.hset(
            keys.worker("w1"),
            mapping={"queue": "fast", "concurrency": 2, "current_jobs": json.dumps(["x"])},
        )
        await redis.rpush(keys.pending("fast", "o"), "a", "b", "c")
        await redis.rpush(keys.pending_sessions("fast"), "o")
        await redis.set(keys.SCHEDULER_LOCK, "holder")

    asyncio.run(scenario())


def samples(response) -> dict[tuple[str, tuple[tuple[str, str], ...]], float]:
    return {
        (s.name, tuple(sorted(s.labels.items()))): s.value
        for family in text_string_to_metric_families(response.text)
        for s in family.samples
    }


def test_metrics_render_counters_histograms_and_gauges(client, redis):
    seed(redis)
    response = client.get("/metrics")

    assert response.status_code == HTTPStatus.OK
    assert response.headers["content-type"].startswith("text/plain")
    found = samples(response)
    fast = (("queue", "fast"),)
    run = (("converter", "pillow"), ("queue", "fast"), ("status", "succeeded"))
    assert found["convertly_conversions_total", (*run[:2], ("status", "succeeded"))] == 3
    assert (
        found["convertly_conversion_failures_total", (("code", "timeout"), ("converter", "pillow"))]
        == 1
    )
    assert (
        found[
            "convertly_conversion_run_seconds_bucket",
            (("converter", "pillow"), ("le", "0.25"), *run[1:]),
        ]
        == 0
    )
    assert (
        found[
            "convertly_conversion_run_seconds_bucket",
            (("converter", "pillow"), ("le", "0.5"), *run[1:]),
        ]
        == 2
    )
    assert (
        found[
            "convertly_conversion_run_seconds_bucket",
            (("converter", "pillow"), ("le", "1.0"), *run[1:]),
        ]
        == 3
    )
    assert (
        found[
            "convertly_conversion_run_seconds_bucket",
            (("converter", "pillow"), ("le", "+Inf"), *run[1:]),
        ]
        == 4
    )
    assert found["convertly_conversion_run_seconds_count", run] == 4
    assert found["convertly_conversion_run_seconds_sum", run] == 1200
    assert found["convertly_batches_created_total", (("kind", "zip"),)] == 2
    assert found["convertly_queue_waiting", fast] == 3
    assert found["convertly_queue_running", fast] == 1
    assert found["convertly_workers", fast] == 1
    assert found["convertly_worker_slots", fast] == 2
    assert found["convertly_workers", (("queue", "slow"),)] == 0
    assert found["convertly_queue_average_run_seconds", fast] == 2
    assert found["convertly_queue_estimated_wait_seconds", fast] == 2  # (3 - 2 + 1) / 2 * 2 s
    assert ("convertly_queue_average_run_seconds", (("queue", "slow"),)) not in found
    assert found["convertly_scheduler_leader", ()] == 1
    assert found["convertly_redis_up", ()] == 1
    assert found["convertly_storage_free_bytes", ()] > 0


def test_metrics_ask_for_openmetrics_get_it(client):
    response = client.get(
        "/metrics", headers={"Accept": "application/openmetrics-text; version=1.0.0"}
    )
    assert response.headers["content-type"].startswith("application/openmetrics-text")


@pytest.mark.usefixtures("redis_down")
def test_metrics_without_redis_report_it_down(client):
    response = client.get("/metrics")

    assert response.status_code == HTTPStatus.OK
    found = samples(response)
    assert found["convertly_redis_up", ()] == 0
    assert not any(name.startswith("convertly_conversions") for name, _ in found)


def test_metrics_can_be_turned_off(client, settings, use_settings):
    use_settings(settings.model_copy(update={"metrics_enabled": False}))
    assert client.get("/metrics").status_code == HTTPStatus.NOT_FOUND


def test_metrics_are_not_in_the_api_contract(client):
    assert "/metrics" not in client.get("/api/openapi.json").json()["paths"]


@pytest.mark.parametrize(
    ("path", "kept"),
    [("/metrics", False), ("/api/v1/health?x=1", False), ("/api/v1/formats", True)],
)
def test_probe_lines_are_dropped_from_the_access_log(path, kept):
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4", "GET", path, "1.1", 200),
        None,
    )
    assert DropProbes().filter(record) is kept
