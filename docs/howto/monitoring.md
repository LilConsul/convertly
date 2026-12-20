# Monitor convertly with Prometheus and Grafana

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-18 | 2026-12-20 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

The API serves Prometheus metrics at `/metrics`. Both compose files have a `monitoring` profile
that starts Prometheus, Grafana (with the Convertly dashboard) and a Redis exporter next to the
stack. The design is in
[the operations spec](../superpowers/specs/2026-12-18-api-operations-design.md).

## Start it

Add the profile to `.env`, then start the stack as usual:

```sh
COMPOSE_PROFILES=monitoring
```

```sh
make up        # dev: Grafana on http://localhost:3000/, Prometheus on http://localhost:9090/
make up-prod   # prod: Grafana on 127.0.0.1:3000 only
```

To have something to look at, add simulated visitors with the `loadtest` profile ([Load-test the dev stack](load-testing.md)). `docker compose --profile monitoring up` does the same for one run. Without the profile, none of
the three services start.

- **Dev:** Grafana opens without signing in (read-only); the admin password is `admin` unless
  `GRAFANA_ADMIN_PASSWORD` is set.
- **Prod:** set `GRAFANA_ADMIN_PASSWORD` in `.env`; Grafana refuses to start without it. Grafana
  listens on `127.0.0.1:3000` only and is never behind the public nginx: reach it over an SSH
  tunnel (`ssh -L 3000:localhost:3000 <host>`). Prometheus publishes no port in prod.
- Prometheus keeps `PROMETHEUS_RETENTION` (default `15d`) of samples in the `prometheus-data`
  volume; Grafana keeps its state in `grafana-data`.

## Where the numbers come from

Workers, the scheduler and the API write counters and histograms to Redis (`metrics:{name}`
hashes, see [Redis keys](../info/redis-keys.md)) inside the same Redis functions that change a
conversion's state, so a metric changes exactly when the state does. The API renders them with
the gauges it reads at scrape time (queue depth, workers, free disk). Every API process answers the
same numbers, so Prometheus scrapes one target, `api:8000/metrics`, on the internal network.

`/metrics` is outside `/api/`. nginx sends only `/api/` to the API, so `/metrics` cannot be reached
from outside (a test checks the nginx config). `METRICS_ENABLED=false` turns the route off.

## Metrics

| Metric | Type | Labels |
|:--|:--|:--|
| `convertly_conversions_total` | counter | `converter`, `queue`, `status` |
| `convertly_conversion_failures_total` | counter | `converter`, `code` |
| `convertly_conversion_retries_total` | counter | `converter`, `queue` |
| `convertly_conversion_wait_seconds` | histogram | `converter`, `queue` (first attempt) |
| `convertly_conversion_run_seconds` | histogram | `converter`, `queue`, `status` (last attempt) |
| `convertly_batches_created_total`, `convertly_batches_finished_total` | counter | `kind`, `status` |
| `convertly_dispatched_total` | counter | `queue` |
| `convertly_queue_waiting`, `_in_flight`, `_running` | gauge | `queue` |
| `convertly_workers`, `convertly_worker_slots` | gauge | `queue` |
| `convertly_queue_average_wait_seconds`, `_average_run_seconds`, `_estimated_wait_seconds` | gauge | `queue` |
| `convertly_batches_open`, `convertly_conversions_running` | gauge | |
| `convertly_scheduler_leader`, `convertly_redis_up` | gauge | 1 or 0 |
| `convertly_storage_free_bytes`, `convertly_storage_min_free_bytes` | gauge | |
| `convertly_build_info` | gauge | `version` |

The recording rules in `src/monitoring/prometheus/rules.yml` add p50 and p95 of wait and run time
per converter (`convertly:conversion_run_seconds:p95`, ...) and the failure ratio.

## Handy queries

Paste these into the Prometheus UI (`http://localhost:9090/`, Graph tab) or a Grafana panel. They
are examples to start from, not part of the dashboard.

Throughput and errors:

```promql
# Conversions per second, by converter
sum by (converter) (rate(convertly_conversions_total[5m]))

# Top 5 converters by failures over the last hour
topk(5, sum by (converter) (increase(convertly_conversion_failures_total[1h])))

# Why conversions fail: the error codes behind the failures, last 24 h
sort_desc(sum by (code) (increase(convertly_conversion_failures_total[24h])))

# Success rate over 30 min (1 = everything worked)
sum(rate(convertly_conversions_total{status="succeeded"}[30m]))
  / sum(rate(convertly_conversions_total[30m]))

# Converters that retry the most (flaky tools or inputs)
topk(5, sum by (converter) (rate(convertly_conversion_retries_total[1h])))
```

Latency:

```promql
# p99 run time per converter (the recording rules stop at p95)
histogram_quantile(0.99, sum by (converter, le) (rate(convertly_conversion_run_seconds_bucket[10m])))

# Slowest converters by p95 run time
topk(5, convertly:conversion_run_seconds:p95)

# Mean run time per converter
sum by (converter) (rate(convertly_conversion_run_seconds_sum[10m]))
  / sum by (converter) (rate(convertly_conversion_run_seconds_count[10m]))

# How long jobs sit in the queue before a worker takes them, p95 per queue
histogram_quantile(0.95, sum by (queue, le) (rate(convertly_conversion_wait_seconds_bucket[5m])))
```

Capacity:

```promql
# Worker slot utilisation per queue (1 = saturated, time to add workers)
convertly_queue_running / convertly_worker_slots

# Jobs waiting per worker slot (above 1 and growing: the queue is building up)
convertly_queue_waiting / convertly_worker_slots

# Returns a series only if the volume runs out of space within 4 h at the last hour's trend
predict_linear(convertly_storage_free_bytes[1h], 4 * 3600) < 0

# Free space above the refuse-uploads threshold
convertly_storage_free_bytes - convertly_storage_min_free_bytes
```

## Alerts

The rules fire in Prometheus (Alerts tab) and show in Grafana. No Alertmanager is configured:
where alerts go is up to the deployment.

| Alert | When |
|:--|:--|
| `ConvertlyApiDown` | Prometheus cannot scrape the API for 1 m |
| `ConvertlyRedisDown` | the API cannot reach Redis for 1 m |
| `ConvertlyNoWorkers` | a queue has no live worker for 2 m |
| `ConvertlyNoScheduler` | no scheduler holds its lock for 1 m |
| `ConvertlyQueueBacklog` | a new job would wait over 10 min, for 10 m |
| `ConvertlyHighFailureRate` | over 20 % of conversions failed over 10 m, with traffic |
| `ConvertlyRedisMemoryHigh` | Redis uses over 90 % of `maxmemory` (with `noeviction`, writes then fail) |
| `ConvertlyStorageLow` | free disk below twice `MIN_FREE_SPACE` |

## Change the dashboard

The dashboard is provisioned from `src/monitoring/grafana/dashboards/convertly.json` and cannot
be saved from the UI. Edit it in Grafana, export it as JSON ("Export for sharing externally" off),
replace the file and restart Grafana. `api/tests/metrics/test_monitoring_files.py` fails when the
dashboard or the rules use a `convertly_*` metric that `/metrics` does not expose, so rename
metrics in the code, the rules and the dashboard together.
