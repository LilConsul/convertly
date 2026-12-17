# Backend

uv workspace, developed on Python 3.14 (`requires-python = "==3.14.*"`). `core` and `cli` are published and also run on newer versions (`>=3.14`). Read this before writing backend code.

## Layout

| Member   | Package            | What belongs here                                                                     |
| -------- | ------------------ | ------------------------------------------------------------------------------------- |
| `core`   | `convertly_core`   | Conversion logic (`engine/`, `framework/`, `formats/`, `converters/`), settings, and in `infra/` what the services share: `Storage`, Redis key names (`keys`), record encoding (`records`), reading records back (`reads`: `load_conversion(s)`, `load_batch(es)` and `load_file(s)`, the one loader every service uses; gone or malformed is None; it takes the caller's client, so core never imports Redis at run time), Lua scripts shared by the services (`scripts`), request-id logging. Pure Python, **no web/queue deps**. `engine/zip_input.py`: zip safety checks (zip-slip, bomb, symlink) and entry extraction — pure, so the CLI can reuse it. `infra/items.py`: item planning shared by the API and the worker's unpack task: `plan_item` (one conversion, reusing an earlier result; None when no live worker can run it, and the caller decides what that means), `plan_batch_items` (a batch's pairs as `plan_pairs` fitted them, each with `plan_item`; validated once, deduped once fitted, a skipped pair in `skipped`, one no worker can run in `failed`), `choose_queue`, `build_item`, `worker_converters`, `entry_file_id` (derived entry file ids). `infra/store.py`: `release_files`, which the API's zip cancel and the worker's unpack share. `formats/archive.py`: the `zip` format (`ArchiveFormat` family in `formats/base.py`), so a zip given to the CLI's `convert` says "unsupported" instead of "cannot tell what kind of file". |
| `cli`    | `convertly_cli`    | Click app (`convertly`). Thin: parse args, call `core`, print.                        |
| `api`    | `convertly_api`    | FastAPI app: upload, job status, download. Never converts in the request.             |
| `worker` | `convertly_worker` | Runs conversions off the queue (taskiq + Redis) via `run_job`. Two task names: `convertly.convert` (`tasks.py`, the existing conversion task) and `convertly.unpack` (`unpack.py`, unpacks a zip batch's archive into ordinary uploads and batch items). The only place for CPU work. |
| `scheduler` | `convertly_scheduler` | The one process (guarded by `scheduler:lock`) that dispatches jobs, queues zip unpacks, requeues lost ones and cleans up. The only service that puts tasks on the queues. Never converts. |

Dependencies point **one way**: `cli`, `api`, `worker` and `scheduler` depend on `core`; `core` imports none of them, and they never import each other. Settings live in two modules. The API, worker and scheduler use one model, `Settings`, in `convertly_core.settings` (`from convertly_core.settings import settings`, a singleton built on import). It composes the engine's `CoreSettings` (`CONVERTLY_*`, also read by the CLI) as `settings.core`; that one lives in `convertly_core.core_settings`, also as a singleton built on import (`from convertly_core.core_settings import core_settings`; tests swap it with the `use_core_settings` fixture in `core/tests/conftest.py`). The engine and the CLI import only `core_settings`, never `settings`, so they never load the service configuration (a test checks it). Add new settings to the right model and to the root `.env.example`.

### CLI modules (`cli/convertly_cli`)

Grouped by domain, like the API: one folder per command, plus `common/` for what every command shares.
Tests mirror the layout (`cli/tests/common/`, `cli/tests/convert/`, ...).

| Module                 | What it does                                                                                       |
| ---------------------- | -------------------------------------------------------------------------------------------------- |
| `app.py`               | The `convertly` group. A bare FILE runs `convert`; no arguments runs the wizard in a terminal; `main` is the console entry point and calls `after_run` in a `finally`: close logging, refresh Tab's catalog, then the right-click menu. |
| `main.py`              | The console script's `main`: answers a Tab from the cached catalog (`completion/fast.py`) before importing the app, else runs `app.main`; `cli` loads on first use. |
| `convert/command.py`   | `convert`: pre-scans the raw arguments to find the converter, then FILE, target, options, conversion. Several files, a glob, a folder or `-r` hand over to `convert/batch.py`. |
| `convert/options.py`   | Converter fields as Click options, in the panel `<Converter> options`; the values the user typed. |
| `convert/prompts.py`   | The only module that imports questionary: the file browser, target picker, option questions and the wizard. |
| `convert/inputs.py`    | Batch inputs: `is_batch` (what was typed, not how much matched), and `expand`, which turns files, globs and folders (`-r`) into sorted, deduplicated `BatchInput`s with their relative paths; hidden files, and files found via a folder or glob under `-o DIR`, are left out (a file named on its own is kept). The hidden `--literal`, which the right-click menu passes, turns globs off, so a file that is gone never matches others. |
| `convert/batch_options.py` | Parses the typed converter options once per converter of the batch, so an option applies where it fits (core records where it was dropped); an option no converter has is the usual "did you mean" error. |
| `convert/runner.py`    | `run_batch`: runs a `BatchPlan` in this process (`--jobs 1`, or one item left) or in a process pool, with at most one slow converter at a time; emits batch events only; handles `--fail-fast` and Ctrl+C (items not started are reported, exit 130); for `--replace`, moves each converted item's original to the trash in this process. |
| `convert/trash.py`     | `--replace`: `move_to_trash` (send2trash, the only module that imports it), the hidden staging name a same-format result waits under, and `replace_original`, which trashes the original and gives the result its name; nothing is ever deleted. On Windows the shell deletes for good where it cannot recycle and says nothing, so `recycle_checked` holds a hard link to the file while it is sent and puts it back when that link is its last name (a drive without hard links refuses). |
| `convert/undo.py`      | The hidden `--undoable`, which the right-click menu passes: once converted, a run's new files move into a hidden staging folder in their folder and one copy of the Windows shell (`Shell.Application` `CopyHere`, allow undo) puts them back, so Explorer's Ctrl+Z removes them; a file whose copy did not arrive is moved back by rename, under a free name if its own is taken (our own half-done copy is replaced). Never "yes to all"; the script stops if a name is taken. Each staging folder's `owner` lock (`gather.try_hold`) lets the next run put back what a killed run left. `convertlyw` holds `place.lock` so clicks convert and place one at a time. Before the end notice. Tests never run it with undo (`cli/tests/conftest.py`). |
| `convert/batch_output.py` | One listener per output mode (rich bars, plain lines, JSON, quiet) over the batch events, the summary and the next-step hint, plus `print_plan` for `--dry-run`. Plain output is ASCII only. |
| `convert/batch.py`     | `run_batch_command`: the batch flow: expand inputs, pick the target, parse options, `plan_batch`, run, print, exit with the batch's status (0, 2 when nothing could happen, 4 when a file failed). |
| `convert/notices.py`   | What `--notify` says when a conversion starts (once planned) and when it ends (one file, a failure, a skip, a batch); file names only. `common/notify.py` shows a `Notice`: a PowerShell toast, `osascript` or `notify-send`, the text passed as data, never raising; `start` does not wait, and `show` waits for it first, and on Windows a run's notices share a tag (`new_tag`), so the end replaces the start. Tests never start a real notifier (`cli/tests/conftest.py`). `Printer(on_failure=...)` is how every failure reaches it. |
| `convert/suggest.py`   | Smart errors: unknown options, missing targets, and "did you mean" suggestions.                    |
| `formats/command.py`   | `formats`: the conversions table; a QUERY (file, format, extension, MIME, category, converter) or flags; `--json`. |
| `formats/select.py`    | Which rows and converters `formats` shows, from its QUERY or its flags.                             |
| `formats/render.py`    | The `formats` output: in a terminal, rounded panels styled from rich-click's theme (like `--help`); plain mode is a borderless table that never relies on colour. |
| `completion/values.py` | The values tab completion offers (`--to` for the typed file, `formats` names, paths), all from core; an error gives no items. |
| `completion/bash.py`, `completion/powershell.py` | Our bash script (paths and words together) and the PowerShell completion Click lacks; both complete a word that can only be a path (has `/` or `\`, or starts with `.` or `~`, and follows no option) in the shell, without starting convertly. `completion/command.py` imports them, which registers both. |
| `completion/words.py`  | Each shell's completion protocol without Click: how the line arrives (`read_args`) and how items go back (`format_items`). |
| `completion/catalog.py` | Builds the completion catalog from the Click app and the registry; `refresh` rewrites it only when it changed, never raises. |
| `completion/cache.py`  | Where the catalog lives: one JSON file per Python environment in the user cache folder (`CONVERTLY_CACHE_DIR` overrides), written atomically. Its fields are in [`docs/info/completion-cache.md`](../../docs/info/completion-cache.md): bump `SCHEMA` and update that page when the catalog's shape changes. |
| `completion/fast.py`   | Answers a Tab from the catalog the way Click would, or returns None so Click answers; tests hold the two to the same output. |
| `completion/command.py` | `completion show|install [SHELL]`: prints or installs the script; detects the shell. |
| `completion/install.py` | Writes the script and adds one marked line to the shell's start-up file, keeping its encoding and line endings; the line only loads the script if it exists. `uninstall` deletes the script and takes the marked line out again (from both PowerShell profiles). |
| `integrate/command.py` | `integrate install` and `uninstall`: adds "Convert with Convertly" to Explorer's right-click menu, or removes it; a usage error off Windows. |
| `integrate/installed.py` | The installed menu, for any system (`Integration`): `install`, `uninstall`, and `refresh`, which `app.after_run` calls after a run that loaded the converters. It compares the menu with the record `install` left (`right-click.json` in the user data folder: environment and entries) and rewrites it only if this environment made it and it is still there; it reads the record before importing anything else, and never raises. |
| `integrate/menu.py`    | The menu as plain data, from core's catalog: the targets each file extension offers.                |
| `integrate/windows.py` | The menu as registry values below `HKCU\Software\Classes`, behind a small `Registry` protocol (in memory in tests). |
| `integrate/gather.py`  | One click starts a process per file: they hand their files over to one of them. Standard library only. |
| `integrate/windowless.py` | `convertlyw TARGET FILE` (or `--pick FILE`), which the menu starts: no console, so every ending is one notification. Gathers the click's files, moves to the home folder before settings load, then runs `convert --notify` in this process and logs to `right-click.log` in the cache folder. Imports the app only once it has files. |
| `integrate/console.py` | The console window behind "Other...": `convert` without a target, then it waits for Enter.          |
| `common/detection.py`  | A quick guess at a file's format from its first 4 KB that never raises, for the `convert` pre-scan and tab completion. |
| `common/output.py`     | The output modes (rich, plain, JSON, quiet), progress, logging setup, and `show` (prints renderables to stdout).                           |
| `common/errors.py`     | Renders a core error on stderr and exits with its status; the "cannot read" wording.                                         |
| `common/exit_codes.py` | The exit status for each error code, and the exit-code table in `--help`.                          |
| `common/powershell.py` | Runs one of the CLI's PowerShell scripts: `command(package, name)` reads `ps1/<name>` next to the module and passes its text with `-Command` (`-File` obeys the execution policy, which refuses script files on a default Windows). |

A new command gets its own folder with a `command.py`; a module moves to `common/` once a second command
needs it.

PowerShell always lives in `.ps1` files, never in Python strings: a module's scripts go in a `ps1/` folder
next to it and run through `common/powershell.py`. Data reaches a script through its environment, never
as part of its text.

The user guide is [`docs/cli/`](../../docs/cli/README.md), one page per command. A change to a command's
flags, output or exit codes updates its page in the same PR: the flag tables copy `--help` word for word,
and every example shows the output of a real run. A new command gets its own page and a row in the index.

A parameter with a known set of values gets a `shell_complete=` from `completion/values.py`, so tab
completion offers only valid values; the values come from core.

Tab is answered before the app is imported (`main.py` → `completion/fast.py`), from a catalog that
`app.main` refreshes after any run that loaded the converters or answered a Tab. So `main.py`,
`completion/fast.py`, `cache.py`, `words.py`, `common/detection.py`, `convertly_core/__init__.py`
and `convertly_core.formats` import only the standard library and each other, and avoid the slow
parts of it too (`dataclasses`, `logging`, `zipfile`, `tempfile`): `test_entry.py` checks it. A new
completion callback in `values.py` also needs its kind in `catalog._CALLBACKS` and an answer in
`fast._values`, or that value falls back to the slow path; add its case to `test_fast.py`.

The CLI is the only place with terminal code: prints, prompts and colour. Shared lookups (formats, the
targets a source can become, converter pairs) come from `convertly_core.framework.catalog` and
`registry`, never from copies in `cli`. The catalog's Pydantic models (`Catalog`, `FormatRow`, `ConverterInfo`, in `framework/catalog_schemas.py`) are the
public formats shape: `convertly formats --json` prints them and the API returns them, so change them as an API change. Tests that need an interactive terminal switch
`prompts.is_interactive` with `monkeypatch`; they never depend on the real terminal of the run. The
autouse fixtures in `cli/tests/conftest.py` give every test its own cache and data folders and refuse
the real registry, so no test touches a developer's completion or right-click menu.

Everything the API, worker and scheduler keep in Redis (key names, types, who writes and reads them, lifetimes) is in [`docs/info/redis-keys.md`](../../docs/info/redis-keys.md). Build key names with `convertly_core.infra.keys` and encode hashes with the models in `convertly_core.infra.records` (times are epoch milliseconds), never by hand. Change several keys at once in a Lua script (`redis.eval`), so Redis applies it atomically; pass every key in `KEYS`. Lua always lives in `.lua` files, never in Python strings: shared scripts in `convertly_core/infra/lua/` (exposed as constants by `convertly_core.infra.scripts`), a service's own scripts in a `lua/` folder next to the module that runs them, loaded with `load_lua(package, name)`; embedded functions (`EMIT_FN`, `TAKE_FILE_FN`, `KEEP_LISTED_FN`, `PRUNE_ACTIVE_FN`, ...) are joined to them in Python. Reuse an embedded function rather than copying its Lua (appending an event is `append_event`, a TTL that never shortens is `expire_not_before`); a script that runs another's logic on its own arguments reads them in that script's layout (`release_held_at` reads `release_held_args`', `cancel_at` reads `cancel_args`'). Update that file in the same PR when you add or change a key.

File contents go through the `Storage` abstract base class (`convertly_core.infra.storage`; `LocalStorage` on `STORAGE_DIR`): content-addressed blobs under `blobs/ab/cd/<sha256>`, staged in `tmp/` and moved into place with an atomic rename. When the blob already exists, `save_file` returns False and keeps the staged copy: take the blob's reference (the Redis script) first, then call `finish_save`, which restores the blob from that copy if the scheduler deleted it meanwhile and removes the copy. Never build blob paths yourself.

Tests that span members (the in-process end-to-end test) live in `src/backend/integration_tests/`. Its `conftest.py` also holds the shared fixtures (`use_settings`, the settings cache reset), which `api/tests/conftest.py` imports; there is no conftest at the backend root.

## Commands

Run from `src/backend` (or use `make <target>-be` from the repo root):

```sh
uv sync --all-extras                  # install everything
uv add --package convertly-api httpx  # add a dependency to one member
uv add --dev <tool>                   # dev-only tool for the whole workspace
uv run pytest                         # parallel (-n auto) + coverage; `-n 0` to debug
uv run ruff check --fix . && uv run ruff format .
uv run ty check                       # strict: every rule is an error
```

Dependencies are pinned exactly with `==` to the locked version (never `>=`); after `uv add`, change the `>=` it writes to `==`. Dependabot bumps the pins.

ruff (the very broad rule set in `pyproject.toml`), ty and pytest must pass. The pre-commit hooks run all three.

## Python 3.14 style

- **Type everything.** No bare `Any`, except where adapter code really needs it. Prefer `object` plus narrowing.
- **Aliases and generics use PEP 695**: `type Converter = Callable[[Path, Path], None]`, `class Cache[T]: ...`, `def first[T](xs: list[T]) -> T`. No `TypeVar`, `Generic` or `TypeAlias`.
- **Annotations are lazy (PEP 649/749).** Never write `from __future__ import annotations` or quoted forward references. Import names used only in annotations under `if TYPE_CHECKING:`. ruff's `TC` rules enforce this.
- **`except A, B:`** without parentheses (PEP 758). `except*` for `ExceptionGroup`s from task groups.
- **Template strings (PEP 750)** (`t"..."`, `string.templatelib.Template`) when values must be escaped or kept separate from the template, e.g. building a command line or a query. Never interpolate user input into a shell string; pass `subprocess` an argument list.
- **`match`** for branching on structure (format pairs, parsed messages), not as a long `if/elif`.
- Use `typing.override` on overridden methods, `Self` for fluent/clone methods, and `TypedDict` with `ReadOnly[...]` for dict-shaped payloads.
- **Data**: `@dataclass(frozen=True, slots=True)` for internal values, Pydantic v2 models at boundaries (API bodies, settings, queue messages). No loose `dict[str, Any]` passed around.
- **Paths**: `pathlib.Path` everywhere, never `os.path`. Pass paths, not open file handles, between layers.
- **Async**: use `asyncio.TaskGroup` for concurrent work, never bare `create_task` you do not await. Never block the event loop. File conversion, subprocesses and other CPU-heavy work go to the worker, not into an `async def` endpoint.
- Small functions (mccabe max complexity 10), early returns, no commented-out code.

## FastAPI (`api`)

- **Layout: one folder per domain, three layers.** `system/`, `sessions/`, `files/`, `conversions/`, `batches/`, `shares/` each hold (a domain with no Redis keys of its own, like `shares/`, has no repository):
  - `router.py`: HTTP only. Parse the request, call the service, map the result to a `...Out` model, set status and headers. No Redis calls and no business rules.
  - `service.py`: the domain logic (validation, ownership checks, what to store, what to queue). Raises a subclass of `ApiError` (`NotFoundHttpError("File")`, `FileInUseHttpError`, ...). Calls its own repository, or another domain's repository or service (conversions reads source files through `files.repository`).
  - `repository.py`: Redis reads and writes only, with keys from `convertly_core.infra.keys`, records from `convertly_core.infra.records`, and Lua scripts for anything touching several keys.
  - `schemas.py`: the domain's `...In` / `...Out` models (with `Out.of(record)` constructors) and its `href` helpers.
  - Extra modules when a domain needs them: `sessions/dependencies.py` (`SessionDep`, `OptionalSessionDep`, setting the cookie), `files/uploads.py` (the streaming multipart reader and an upload route's intake, `receive_checked_upload`), `files/responses.py` (`file_response`: the download answer both `GET /files/{id}/content` and `GET /shared/{token}` send), `shares/tokens.py` (share tokens: the conversion id and expiry, signed by `common/signing.py` for the purpose `share-link`), `batches/archive.py` (`stream_zip`: a batch's results as a zip written while it is sent). A batch is a thin index over ordinary conversions: its pairs are planned by the CLI's batch rules (`convertly_core.engine.batch.plan_pairs`; archive names by `number_clashes`, never a copy in the API), then become items with `convertly_core.infra.items.plan_batch_items` (validated once, by `plan_pairs`; a pair no worker can run fails alone), and its idempotency goes through `conversions.service.idempotent` (namespace `batch`, conversions use `conversion`); its counts are always computed from the items (`convertly_core.infra.batches`), never stored as counters, and reads use the counts the scheduler last published. A zip batch is stored `unpacking` by the API (which queues nothing: the scheduler's `batches` job kicks its `convertly.unpack` task once, marking `kicked_at`), and its items are planned by the worker's unpack task (`convertly_worker/unpack.py`) with the same `plan_pairs` and `plan_batch_items`, not by the API, and stored by `CREATE_UNPACKED` (core), which shares the item creation with the file batch's `CREATE_BATCH` (`add_items_fn.lua`); the API stores the zip batch `unpacking` with `STORE_UNPACKING`.
  - `openapi.py`, when a route documents what FastAPI cannot infer from its signature (a body it reads itself, `FileResponse` statuses and headers): the `openapi_extra` / `responses` dicts, the route's error tuples and its `type ...Header = Annotated[...]` aliases. The router only refers to them, so it stays HTTP-only and short. Shared pieces (`BINARY`, `header()`) are in `common/openapi.py`; a model a route refers to by `$ref` is registered with `openapi.install(app, request_models=...)` in `main.py`.

  `common/` holds what every domain uses: `errors.py` (the error model, codes and `...HttpError` classes, `error_responses`), `handlers.py` (the exception handlers that answer every error with that body; `install`), `middleware.py` (request ids), `openapi.py`, `dependencies.py` (`RedisDep`, `ReaderDep`: the per-process Redis stream reader, `StorageDep`), `cookies.py` (the session cookie's name and path, the header that clears it, and `SESSION_COOKIE_STATE`: the cookie the session dependency issued, re-sent on every error response; `SessionExpiredHttpError(clear_cookie=True)` uses the header), `csrf.py` (`CsrfMiddleware`: a cookie-authenticated non-GET/HEAD/OPTIONS request under `/api/` needs a non-empty `X-Requested-With`, bearer requests are exempt), `ratelimit.py` (`RateLimitMiddleware`, inside the CSRF guard: counts every request under `/api/` except `health`, `ready` and `OPTIONS` before routing and before reading the body, in one fixed 60 s window per bucket (`session`, `upload`, `write`, `read`, picked by `bucket_of` from method and path), per session and per IP (an IP gets twice the session limit; `session` is per IP only; IPv6 counted by its `/64`); over the limit is `429 rate_limited` with `Retry-After` and `X-RateLimit-*`, Redis down a `503`; `count_new_session` counts a session made by the session dependency against its IP's `session` bucket; `RATE_LIMITS_ENABLED=false` turns it off), `logfilter.py` (`MaskSharedTokens`, installed on `uvicorn.access` by `create_app`: replaces the token in `/shared/{token}` paths with `***`), `signing.py` (`sign` / `verify` of `<payload>.<signature>` for a purpose: the key is `HMAC(SESSION_SECRET, purpose)`, so a session credential (`session`) never passes as a share token (`share-link`) nor the reverse; a new signed value gets its own purpose; also `b64encode` / `b64decode`, base64url without padding), `pagination.py` (`PageQuery`, `Page[T]` with `next` and `prev` links, `walk_index` returning a `Window`, `PageStart`: keyset pagination over a ZSET index in both directions, and `window_of`: the same pages over records already in memory, e.g. looked up by id; new list routes reuse it), `filtering.py` (`FilterQuery`: repeatable query filters, OR within a field, AND across fields), `http.py` (header rules no domain owns, e.g. `etag_matches`), `docs.py` (the `/api/docs` Swagger UI page with the CSRF header), `urls.py` (the API's own paths: `API_ROOT`, `API_V1`, `OPENAPI_URL`, `DOCS_URL`, `REDOC_URL`; code, not settings, because nginx, the Vite proxy and the committed schema depend on them; it imports nothing from the app) and `ids.py`. `router.py` collects the domain routers into `api_router`; `main.py` is the app factory and `run`.
- Every route lives under `/api/v1` (nginx and the Vite dev proxy pass `/api` through unchanged); the docs stay at `/api/docs`. `api_router` in `router.py` carries the `/api/v1` prefix (`urls.API_V1`) and is the only router `main.py` includes. Build paths and `href`s from `API_V1` or a domain's `href` helper, never a `"/api/v1/..."` string.
- **Errors** (`common/errors.py`, handlers in `common/handlers.py`): every 4xx/5xx has one body, `{trace, status_code, errors: [{code, message, more_info, target}]}`. `trace` is the request id; `code` is an `ErrorCode` (adding one is a breaking change); `target` is `{type: field|parameter|header, name: "options.quality"}`. Raise a subclass of `ApiError` (an `HTTPException`), never `ApiError` itself; each is named `...HttpError` so it never shadows the core error of the same name: each one fixes its `status_code`, `code` and default `message` (and may fix a default `target`), so a raise passes at most a more precise message, `target=` or `headers=` (`raise NotFoundHttpError("File")`, `raise InvalidFieldHttpError("...", target=...)`, `raise ServiceUnavailableHttpError(*problems)`). Every `ErrorCode` has its subclass, so a new code is a new subclass (under `BadRequestHttpError` for a `400`); a distinct case of one code gets its own subclass with its own default message (`MalformedBodyHttpError`, `MissingFilePartHttpError`) rather than a helper that picks a class. The one exception is `ItemHttpError`: a batch item's errors, raised with the status and error entries that item caused (from `handlers.core_errors_out` or the `ApiError` it raised), each target prefixed with the item's path (`items[3].options.quality`). Routes document their errors with `responses=error_responses(SessionExpiredHttpError, NotFoundHttpError, ...)` (classes only: each is documented with its default message), never hand-written `{"model": ErrorResponseOut, ...}` dicts: it makes the error body JSON on any route, SSE included, and joins the errors of one status into one description. A `ConvertlyError` is answered as the class `CORE_ERRORS` gives its code; validation errors are `400` (never `422`, which is also stripped from the OpenAPI schema); Redis being unreachable is `503` + `Retry-After`. Never `HTTPException` with a free-form `detail` in new code.
- **Request ids** (`common/middleware.py`): `X-Request-ID` is taken from the client if it is 1-128 of `[A-Za-z0-9._-]`, else a new UUID4; it is echoed, put on every log line (`convertly_core.infra.logs`), used as `trace`, and carried in the `Job` to the worker's logs.
- **Sessions** (`sessions/`, #52): anonymous, a 256-bit random token signed by `common/signing.py` for the purpose `session` (HMAC-SHA256 with a key derived from `SESSION_SECRET`), sent as the `convertly_session` cookie (`HttpOnly; SameSite=Strict; Path=/api`, `Secure` unless `COOKIE_SECURE=false`) or as `Authorization: Bearer` (from `POST /api/v1/sessions`). The bearer token is for the CLI and scripts only: the browser frontend never calls `POST /api/v1/sessions` and never handles tokens; its session comes from the cookie, set automatically on the first `GET /api/v1/session` or state-changing request. Redis stores only the token's SHA-256 (the "owner") in `session:{owner}`, with a sliding TTL; every request that uses the cookie sends it again, so its `Max-Age` slides too. `GET /api/v1/session` and state-changing POSTs use `SessionDep` (creates one); owned reads use `OptionalSessionDep` (no session: `404` or an empty list, no cookie). A forged or expired credential is `401 session_expired` and clears the cookie. Another session's resource is always `404`, never `403`. A state-changing request that authenticates by cookie needs a non-empty `X-Requested-With` header (any value), else `403 csrf_header_missing`; bearer requests are exempt (`CsrfMiddleware`). Both credentials are FastAPI security schemes in `sessions/dependencies.py` (`SessionToken`: `HTTPBearer`, `SessionCookie`: `APIKeyCookie`, both `auto_error=False`; `optional_session` decides), so every route that reads a session lists them in OpenAPI and `/api/docs` has *Authorize*. `/api/docs` is our own Swagger UI page (`common/docs.py`, FastAPI's `docs_url` is off): its `requestInterceptor` adds `X-Requested-With`, so cookie writes work from "Try it out". The header is not auth, so it is no security scheme.
- **Quotas** (#52, #46): a session's files (uploads and results) may take `SESSION_STORAGE_QUOTA` bytes, kept in `quota:{owner}` by the shared file scripts; an upload is checked before its body is read (`Content-Length`, else `max_upload_size`) and again atomically by `create_upload.lua`, over it is `413 storage_quota_exceeded`. Results are never refused. A session may have `MAX_ACTIVE_CONVERSIONS` queued or running conversions (`convs:active:{owner}`, checked by `create_conversion.lua`), over it is `429 active_conversions_limit`. A batch's items over the free slots wait `held` instead of being refused, so a session may have only `MAX_OPEN_BATCHES` unfinished batches (`batches:open:{owner}`, checked by `open_batch_fn.lua` in `create_batch.lua`, and in `store_unpacking.lua` for a zip batch, which counts from its submit while it unpacks), over it is `429 open_batches_limit`. `GET /limits` reports these limits and `GET /session` the session's `storage_used` and `active_conversions`.
- **Free space** (`files/uploads.py`, `check_free_space`): before an upload's body is read, the disk's free space minus the expected size below `MIN_FREE_SPACE` is `503 storage_full`, logged at `warning` with the free bytes.
- **Logs carry no secrets**: never log a session credential, a share token, an `Authorization` or `Cookie` value, or a file name (log the file id). `test_log_hygiene.py` captures the API logs while a file is uploaded, converted (the worker step is faked), shared and downloaded and checks them; the worker and scheduler log calls were audited by hand. What is stored and logged is in [`docs/info/privacy.md`](../../docs/info/privacy.md).
- Public reads (`health`, `ready`, `limits`, `formats`) never need or set a session.
- Endpoints are `async def`, typed with a response model (`-> JobOut` or `response_model=`), and never return raw dicts in new code.
- Status codes are `http.HTTPStatus` members (`HTTPStatus.NOT_FOUND`, `status_code=HTTPStatus.CREATED`, `responses={HTTPStatus.CONFLICT: ...}`), never bare numbers in code.
- **Settings are not a dependency.** Import the cached singleton, `from convertly_core.settings import settings`, wherever a value is needed (routers, services). Never `SettingsDep` or `Depends(get_settings)`. Tests swap it with the `use_settings` fixture (`integration_tests/conftest.py`). Other dependencies use `Annotated` aliases (`RedisDep`, `SessionDep`, ...); reuse them rather than repeating `Depends(...)`.
- The OpenAPI schema is part of the contract with the frontend. It is exported to `docs/openapi.json` (`python -m convertly_api.export_openapi`), and the frontend types are generated from it. The pre-commit hooks regenerate both when `api/` or `core/` changes; stage the regenerated files with your change. `make api-types` does it by hand.
- Request and response schemas are Pydantic models named `...In` / `...Out`. Validate size and type limits from `settings` before accepting an upload. Document values with `Field(examples=[...])` on each field, never a hand-written example of the whole model (it drifts from the fields); Swagger builds the example from them, nested models included. A model shared with the CLI (the catalog in `core`) is documented the same way. `test_models_have_examples` checks it.
- Never leak a stack trace or file-system paths to the client (the worker strips storage paths from conversion errors too).
- FastAPI reads endpoint annotations at runtime, so the `Annotated` aliases in `common.dependencies`, `sessions.dependencies` and the domains' `openapi` modules are exempt from ruff's `TC` rules (`exempt-modules` in `pyproject.toml`); a new module of aliases goes on that list.

## Errors and logging

- Raise specific exceptions with the message inline: `raise ValueError(f"...")`. Chain with `from err`, or use `from None` when the cause is noise.
- `core` raises plain exceptions (`ValueError`, or custom ones subclassing a `ConvertlyError`). Mapping them to HTTP codes or CLI exit codes is the job of `api` and `cli`.
- No blind `except Exception`, except at a process boundary (worker task loop, CLI entry point), and there you log with `logger.exception(...)`.
- Logging: `logger = logging.getLogger(__name__)` per module. Configure logging only in entry points, from `settings.log_level`. f-strings in log calls are allowed. Never `print`, except in CLI output via `click.echo`.

## Tests

- Tests sit in each member's `tests/` folder, mirroring the package's folders (`core/tests/framework/test_registry.py`), are plain functions named `test_*`, and use pytest fixtures and `parametrize`. No unittest classes.
- They run in parallel with xdist, so every test must be independent. Use `tmp_path` for files and `monkeypatch` for env vars. The autouse fixtures in the conftests reset the cached settings and the `CONVERTLY_*` environment after each test; a test that registers converters uses the `isolated_registry` fixture.
- Build settings in tests with `Settings(_env_file=None)` so a local `.env` never leaks in.
- API: `fastapi.testclient.TestClient(app)`; the `client` fixture in `api/tests/conftest.py` installs test settings (`use_settings`) and overrides `common.dependencies` with fake Redis (`fakeredis`, Lua included) and a temporary `LocalStorage`. CI has no Redis, so never need a real one. CLI: `click.testing.CliRunner`.
- Mark tests that need real system tools with `@pytest.mark.integration`, and slow ones with `@pytest.mark.slow`. Unknown markers fail (`--strict-markers`).

## Worker sandbox

The worker runs untrusted input through system tools, so its container is locked down (`docker-compose*.yml`, `worker/Dockerfile`):

- It runs as UID 10001 with a read-only root filesystem; only `/data` (the shared volume) and the tmpfs `/tmp` (also `HOME`) are writable. It sits on the `internal` network only, so it has no egress, and its CPU, memory and `pids` are capped.
- `run_tool` gives each program a private `HOME`/`TMPDIR` inside the job's work dir, and on Linux, when `CONVERTLY_TOOL_MEMORY_LIMIT` is set, starts it under `prlimit --as=<bytes> --cpu=<soft>:<soft+5> --`. A tool killed for memory fails with a message naming the memory limit; one past its CPU time or timeout raises `ToolTimeoutError`. The CPU limit equals the timeout but counts the CPU time of all the tool's threads together (`RLIMIT_CPU`), so a tool using N cores is stopped after about `timeout / N` wall seconds with "used more than N s of CPU".
- `worker/sandbox_check.py` verifies all of this from inside the image (`make sandbox-check`; CI runs it in the worker image build with `docker run`, where `--network none` stands in for the internal network). Add a check there when you add a sandbox rule.

## Labels

Everything in the catalog (`convertly formats --json`, `GET /api/v1/formats`) has a key and a `label`.
Keys (`format`, `category`, `name`, a choice's `value`) are lowercase snake_case: clients send them to
the API and people type them in the CLI, so they never change for display. Labels are for display only,
declared next to what they describe, each with a default, so a new thing is labelled with no extra code.
Formats use their official spelling (`PNG`, `JPEG`, `WebP`, `Markdown`); everything else uses sentence
case with acronyms upper (`Strip metadata`, `Min SSIM`; the acronyms are `_ACRONYMS` in
`framework/options.py`). Clients never keep their own label tables.

| Thing     | Declared as                                    | Default                      |
| --------- | ---------------------------------------------- | ---------------------------- |
| Format    | `label` class attribute (not inherited from a concrete parent) | `name.upper()` |
| Category  | `label=` next to `family=` in the class statement | `family.capitalize()` (singular) |
| Converter | `label` class attribute                        | `sentence_case(name)`        |
| Option    | its JSON-schema title (`Field(title=...)`)     | `sentence_case` of the field |
| Choice    | `json_schema_extra=choice_labels({...})`, merged with `only_for` if both | `sentence_case` of the value |

## Adding a converter

Follow [`docs/howto/extend-core.md`](../../docs/howto/extend-core.md): a converter is a Pydantic `Converter` subclass in `core/convertly_core/converters/`, decorated with `@register`, whose fields are its options. In short:

1. Declare `name`, `sources`, `targets` (canonical format names) and any `requires` (`Module`, `Program`), then implement `_convert(src, target, work_dir)`. Set `label` only when the sentence case of `name` reads wrong, and use `choice_labels({...})` for choice values whose default label reads badly (see Labels).
2. Import the module in `converters/__init__.py`.
3. Call external programs with `run_tool([...])` from `convertly_core.framework` (argument list, no shell, `tool_timeout_seconds` timeout that kills the process tree), never `subprocess` directly. Report progress with `self.report_progress(fraction, stage)`. Add a Python library with `uv add --package convertly-core <lib>`.
4. Add system packages (ffmpeg, LibreOffice, ...) to `worker/Dockerfile` only: to the `fast` stage, or to the `slow` stage for a converter with `queue = "slow"`. The API image must stay slim: it never checks a converter's tools itself, it reads the `converters` each live worker publishes in `worker:{id}` and sends a job to a queue whose workers have the converter.
5. Test with tiny generated fixture files; tests that run a real tool are `integration`-marked.
6. Check that `convertly formats` and `GET /api/v1/formats` list the new pair (the API lists every registered pair, `available` once a live worker can run it).
