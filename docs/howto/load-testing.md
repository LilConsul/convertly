# Load-test the dev stack with Locust

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-18 | 2026-12-18 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

The dev compose file has a `loadtest` profile that starts [Locust](https://locust.io/) with
simulated visitors. They use the API the way the web app does, so the
[monitoring dashboard](monitoring.md) fills with real queues, timings and failures.

## Start it

With the monitoring profile, so you can watch the graphs:

```sh
COMPOSE_PROFILES=monitoring,loadtest   # in .env, then: make up
```

or for one run, next to a stack that is already up:

```sh
docker compose --profile monitoring --profile loadtest up -d
```

- Locust: http://localhost:8089/ starts on its own with `LOADTEST_USERS` visitors (default 30),
  adding `LOADTEST_SPAWN_RATE` per second (default 3). Change the numbers, stop or restart from
  its web UI.
- Grafana: http://localhost:3000/ (Convertly dashboard). Prometheus: http://localhost:9090/.

Stop the load with `docker compose stop loadtest`, or Stop in the web UI. The profile exists only
in the dev stack: never point it at production.

## What a visitor does

Each simulated visitor has its own session cookie and its own client IP (an `X-Forwarded-For`
the dev API trusts), so the API's per-session and per-IP rate limits count many people. It
talks to `api:8000` on the internal network, not through nginx, whose per-IP limit would see
one address. Visitors wait 1 to 5 s between actions and pick, by weight:

| Weight | Action |
|:--|:--|
| 6 | Upload a generated PNG (64 to 1024 px), convert it to JPEG or WebP, poll until done, download the result |
| 3 | Browse `/formats`, `/converters`, `/limits`, `/queue` |
| 2 | List their conversions and files |
| 1 | Submit a batch of 2 to 5 files, poll it, download the archive |
| 1 | Submit a large WebP conversion and cancel it at once |
| 1 | Upload a broken PNG and convert it (fails with `invalid_input`) |

The scenarios are in `src/loadtest/locustfile.py` (standard library and Locust only). More
visitors than the workers can serve make the queue grow: watch `convertly_queue_waiting`, the
estimated wait and the wait p95 rise, and `ConvertlyQueueBacklog` fire after 10 minutes.
