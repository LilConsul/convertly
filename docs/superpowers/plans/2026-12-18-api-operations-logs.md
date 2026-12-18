# API operations: JSON logs and error pages implementation plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-18 | 2026-12-18 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `LOG_FORMAT=text|json` with the request id on every line in all three services, and `more_info` pointing at a generated page with one anchor per error code.

**Architecture:** A standard-library `JsonFormatter` in `convertly_core.infra.logs`, installed by `configure_logging(level, fmt=, service=)` in every entry point (uvicorn propagates to the root; the worker reconfigures in its process on `WORKER_STARTUP`). Error explanations live next to the enums in core; `convertly_api.error_docs` renders `docs/error-codes.md`, written by the same exporter as `docs/openapi.json`, so the hook, `make api-types` and CI's drift check cover both.

**Tech Stack:** Python 3.14 `logging`, FastAPI, uvicorn, taskiq, nginx envsubst.

**Spec:** `docs/superpowers/specs/2026-12-18-api-operations-design.md` (§3.7–3.8)

## Global Constraints

- JSON fields: `time` (ISO 8601 UTC, ms, `Z`), `level`, `logger`, `message`, `service`, `request_id` (null outside a request), `conversion_id` (null when none), `exc_info` when present; `http` {`client`, `method`, `path`, `version`, `status`} for `uvicorn.access`. Nothing else.
- `LOG_FORMAT` default `text`; prod compose sets `json` for api, worker, scheduler.
- `ERROR_DOCS_URL` default `https://github.com/LilConsul/convertly/blob/master/docs/error-codes.md`; `more_info = f"{ERROR_DOCS_URL}#{code}"`.
- Commits: Conventional Commits, `Refs #45 #44`.

## Review Focus

- The share-token mask still applies in JSON (`http.path` masked): Task 1 test.
- A log call with `%` args and an exception renders one valid JSON line: Task 1 test.
- `test_log_hygiene.py` passes in both formats: Task 2.
- A new `ErrorCode` without an explanation fails a test: Task 3.
- nginx's 429 body is valid JSON with the configured link: Task 3 (template rendered in a test).

---

### Task 1: JSON formatter and conversion id

**Files:** Modify `core/convertly_core/infra/logs.py`, `core/convertly_core/settings.py` (`log_format: Literal["text", "json"] = "text"`), `.env.example`. Test `core/tests/infra/test_logs.py`.

**Interfaces:** `conversion_id: ContextVar[str | None]`; `JsonFormatter(service: str)`; `configure_logging(level: str, *, fmt: Literal["text","json"] = "text", service: str = "convertly") -> None`; `formatter(fmt, service) -> logging.Formatter`.

- [ ] Tests: one line parses as JSON with exactly the fields above; `request_id`/`conversion_id` from context; `exc_info` holds the traceback; an access record yields `http` with the masked path; text format unchanged.
- [ ] Implement; commit `feat(be): add json logs`.

### Task 2: Wire every entry point

**Files:** `api/convertly_api/main.py` (`run`: `configure_logging(..., fmt=settings.log_format, service="api")`, `uvicorn.run(log_config=None)`), `worker/convertly_worker/main.py` + `app.py` (`WORKER_STARTUP` calls `configure_logging(service="worker")`; `tasks.process` sets `conversion_id`), `scheduler/convertly_scheduler/main.py` (`service="scheduler"`), `scheduler/convertly_scheduler/dispatcher.py` (`_dispatch_one` sets `request_id` and `conversion_id`), `docker-compose.prod.yml` (`LOG_FORMAT: json`), `api/tests/test_log_hygiene.py` (parametrize over formats), `docs/info/privacy.md`.

- [ ] Tests: `run()` passes `log_config=None` (monkeypatched `uvicorn.run`); worker startup reconfigures the root handler; dispatch logs carry the conversion's request id; hygiene in both formats.
- [ ] Commit `feat(be): log json from the api, worker and scheduler`.

### Task 3: Error-code pages

**Files:** `core/convertly_core/errors.py` (`ERROR_DOCS: Final[dict[str, str]]`), `api/convertly_api/error_docs.py` (`render() -> str`), `api/convertly_api/export_openapi.py` (also writes `docs/error-codes.md`), `api/convertly_api/common/errors.py` (`error_out` uses `settings.error_docs_url`), settings + `.env.example` (`ERROR_DOCS_URL`), `.pre-commit-config.yaml` (hook `files` adds `^docs/error-codes\.md$`), `.github/workflows/ci.yml` (diff includes it), `src/nginx/templates/snippets/api.conf.template`, `src/nginx/15-rate-limits.envsh`, `src/nginx/Dockerfile` (filter), compose nginx env, `docs/error-codes.md` (generated), `src/backend/AGENTS.md`, root `AGENTS.md`.

- [ ] Tests: every `ErrorCode`, `BatchErrorCode`, `UnpackErrorCode` value has an `ERROR_DOCS` entry; the page has a `### {code}` heading per code with its HTTP status; the committed page equals `render()`; an error body's `more_info` is `{ERROR_DOCS_URL}#not_found`; the nginx template's 429 body is valid JSON after substituting the URL.
- [ ] `make api-types`; `make check`; commit `feat(shared): link error codes to their docs`; open PR.
