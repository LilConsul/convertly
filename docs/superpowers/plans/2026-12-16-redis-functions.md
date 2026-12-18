# Redis Functions Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-16 | 2026-12-18 | [yehorkarabanov](https://github.com/yehorkarabanov) |

> [!NOTE]
> This plan was first carried out on a branch cut from the zip-batch work. Once #121 and #124 were merged,
> the refactor was redone on `master` along the same tasks; the libraries then gained the batch functions
> (`cancel_batch`, `store_unpacking`, `create_unpacked`, `publish_batch`, `finish_batch`). The
> [spec](../specs/2026-12-16-redis-functions-design.md) holds the final library table and API
> (`Function` constants, `call(redis, FUNCTION, keys, argv)`, `load_at_startup`); the task lists below
> record the original order. The review of #128 then replaced the three libraries with one, grouped by
> folder and named after a hash of its text, and gave each `Function` its argument builder and reply type;
> the spec describes that design, not the tasks below.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace every `redis.eval(SCRIPT, ...)` with Redis Functions: three Lua libraries loaded once with `FUNCTION LOAD` and called by name with `FCALL`.

**Architecture:** Core gets a pure helper module (`convertly_core.infra.functions`: a `Library` type, `load`, `call`) and the shared library `convertly_state`. The API and the scheduler each get one small library of their own. Every service loads its libraries at startup; `call` reloads a library and retries once when Redis answers `Function not found`, which also makes a fresh fakeredis in a test load itself on first use.

**Tech Stack:** Python 3.14, redis-py 8.2 (`fcall`, `function_load`), Redis 8, fakeredis 2.41 (`[lua]`), pytest, uv.

**Spec:** [`docs/superpowers/specs/2026-12-16-redis-functions-design.md`](../specs/2026-12-16-redis-functions-design.md)

## Global Constraints

- No change to keys, key contents, what a function does or what it returns. The existing tests for every script are the regression suite: only the line that runs the script changes.
- All keys keep going in `KEYS`.
- `convertly-core` keeps no Redis dependency (`core/pyproject.toml` lists only pydantic): `functions.py` imports nothing from `redis`.
- No Lua is joined or templated in Python. Each helper is one `local function` at the top of its library.
- Function names are global across libraries in Redis: unique across the three files.
- Each library file starts with `#!lua name=<library>`; each function keeps its old doc comment (`KEYS`, `ARGV`, return) above its `redis.register_function{...}`.
- Callbacks are written `callback = function(KEYS, ARGV) ... end`, so the old script bodies move in unchanged.
- `EVENTS_MAXLEN` stays `1000` in `scripts.py`; libraries that emit declare `local EVENTS_MAXLEN = 1000`.
- Commands run from `src/backend` with `uv run pytest ...`; `make check` from the repo root before the PR. LF line endings, UTF-8.
- Commits: Conventional Commits, scope `be`, `Refs #104`.

## Review Focus

1. Redis loses its functions while services run (`FUNCTION FLUSH`, a fresh volume): the next call reloads and succeeds, with no service restart (Task 1 test).
2. A function that fails for its own reason (a Lua error, a wrong-type key): `call` raises it as is and does not reload in a loop (Task 1 test).
3. Two libraries register the same function name: loading all three into one Redis must succeed (Task 5 test).
4. `EVENTS_MAXLEN` in Python and in the Lua libraries drift apart (Task 2 and Task 4 tests).
5. A service starts and loads what it calls: after startup, its functions exist in Redis before the first request or tick (Tasks 2, 3, 4 tests).

---

### Task 1: Library loader and call helper in core

**Files:**
- Create: `core/convertly_core/infra/functions.py`
- Test: `core/tests/infra/test_functions.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Library: name: str; text: str`
  - `def read_library(package: str, file: str) -> Library`: reads `lua/{file}` in `package` (`importlib.resources`, UTF-8), takes `name` from the first line `#!lua name=<name>`; raises `ValueError` when that line is missing.
  - `def is_missing_function(exc: BaseException) -> bool`: `"Function not found" in str(exc)` (the text redis-py and fakeredis both give).
  - `async def load(redis: FunctionClient, *libraries: Library) -> None`: `function_load(lib.text, replace=True)` for each.
  - `async def call(redis: FunctionClient, library: Library, function: str, keys: Sequence[str], argv: Sequence[str]) -> Any`: `fcall(function, len(keys), *keys, *argv)`; on an exception for which `is_missing_function` is true, `load(redis, library)` and call once more; anything else, or a second failure, propagates.
  - `class FunctionClient(Protocol)` with async `fcall` and `function_load`, so the module never imports `redis`. If `ty` rejects redis-py's client against it, loosen the parameter to `Any` with a comment.

- [ ] **Step 1: Write the failing tests** in `core/tests/infra/test_functions.py`, with a test library in `core/tests/infra/lua/test_lib.lua` (`#!lua name=convertly_test`, function `echo` returning `ARGV[1]`, function `boom` doing `return redis.error_reply('boom')`), read with `read_library("tests.infra", "test_lib.lua")` or via a path the test builds (use whichever import path pytest gives the tests package):
  - `test_read_library_takes_the_name_from_the_header`: `lib.name == "convertly_test"`, `lib.text.startswith("#!lua name=convertly_test")`.
  - `test_read_library_without_header_raises`: a file without the header raises `ValueError`.
  - `test_call_loads_a_missing_library_and_retries`: fresh `fakeredis.FakeAsyncRedis(decode_responses=True)`; `await call(redis, lib, "echo", [], ["hi"]) == "hi"`.
  - `test_call_recovers_after_function_flush`: `load`, `await redis.function_flush()`, then `call(... "echo" ...) == "hi"`.
  - `test_call_raises_a_function_error_without_reloading`: `call(... "boom" ...)` raises `redis.ResponseError` with `"boom"`; patch `load` (monkeypatch on the module) to count calls and assert it was called 0 times.
  - `test_call_gives_up_after_one_retry`: a `Library` whose text does not register the called name; `call` raises a `ResponseError` matching `Function not found`, and the library was loaded exactly once.

- [ ] **Step 2: Run** `uv run pytest core/tests/infra/test_functions.py -v`. Expected: FAIL, `ModuleNotFoundError: convertly_core.infra.functions`.

- [ ] **Step 3: Implement** `core/convertly_core/infra/functions.py` with the interfaces above and a module docstring saying what a library is, that services load theirs at startup and that `call` reloads once.

- [ ] **Step 4: Run** `uv run pytest core/tests/infra/test_functions.py -v`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(be): add redis functions loader and call helper`.

---

### Task 2: The `convertly_state` library

Moves every function that uses a shared helper or is called by more than one service into one library, and switches all their callers.

**Files:**
- Create: `core/convertly_core/infra/lua/state.lua`
- Delete: every file in `core/convertly_core/infra/lua/` except `advance.lua`, `claim_orphan.lua`, `drop_stale_running.lua` (Task 4 moves those); `api/convertly_api/conversions/lua/create_conversion.lua`; `api/convertly_api/files/lua/create_upload.lua`; `scheduler/convertly_scheduler/lua/set_position.lua`
- Modify: `core/convertly_core/infra/scripts.py`; `api/convertly_api/{batches,conversions,files}/repository.py`; `worker/convertly_worker/{tasks,progress,unpack,app}.py`; `scheduler/convertly_scheduler/{batches,cleanup,dispatcher,recovery,queue_timeout}.py` (every file that evals a state script; find them with `grep -rn "redis.eval(" --include=*.py */convertly_*`)
- Test: `core/tests/infra/test_scripts.py`, `core/tests/infra/test_batches.py`, the API, worker and scheduler tests that eval these scripts (`grep -rn "\.eval(" --include=*.py */tests`), new `worker/tests/test_startup.py`

**Interfaces:**
- Consumes: `Library`, `read_library`, `load`, `call` (Task 1).
- Produces, in `convertly_core.infra.scripts`:
  - `STATE: Final[Library] = read_library("convertly_core.infra", "state.lua")`, name `convertly_state`.
  - Function-name constants (string = the registered name): `TAKE_FILE = "take_file"`, `TAKE_UPLOAD = "take_upload"`, `RELEASE_FILE = "release_file"`, `CREATE_UPLOAD = "create_upload"`, `CREATE_CONVERSION = "create_conversion"`, `START = "start"`, `PROGRESS = "progress"`, `SUCCEED = "succeed"`, `FINISH = "finish"`, `CANCEL = "cancel"`, `REQUEUE = "requeue"`, `REPEND = "repend"`, `SET_POSITION = "set_position"`, `CREATE_BATCH = "create_batch"`, `RELEASE_HELD = "release_held"`, `END_UNPACK = "end_unpack"`.
  - Every `*_args` builder unchanged. `EMIT_FN`, `TAKE_FILE_FN`, `JOIN_ROTATION_FN`, `RELEASE_HELD_FN`, `_HOLDS_FN`, `_KEEP_LISTED_FN` are removed. `ADVANCE`, `CLAIM_ORPHAN`, `DROP_STALE_RUNNING` (texts) and `load_lua` stay until Task 4/5.
  - The API's `create_conversion` and `create_upload` argument building stays in the API repositories, the scheduler's `set_position` arguments in `dispatcher.py`; only their Lua moves.

- [ ] **Step 1: Switch the tests first.** In every test that runs a state script: sync core tests get their `redis` fixture to load `STATE` (`redis.function_load(STATE.text)`) and replace `redis.eval(X, ...)` with `redis.fcall(X, ...)`, arguments unchanged; async tests replace `redis.eval(X, len(k), *k, *a)` with `call(redis, STATE, X, k, a)`. In `api/tests/test_conversions.py::test_redis_failure_on_submit_leaves_nothing_pinned` patch `fakeredis.FakeAsyncRedis.fcall` instead of `eval`. Add to `core/tests/infra/test_scripts.py`:
  - `test_state_library_events_maxlen_matches_python`: `re.search(r"local EVENTS_MAXLEN = (\d+)", STATE.text)` equals `EVENTS_MAXLEN`.
  - `test_state_library_registers_every_name`: after loading into a fresh fake, `function_list(library="convertly_state")` holds exactly the names listed above.

  Add `worker/tests/test_startup.py::test_startup_loads_the_state_library`: run the worker's `_startup` with `redis_client` patched to return a `FakeAsyncRedis`, then `function_list(library="convertly_state")` is not empty (cancel the heartbeat task afterwards).

- [ ] **Step 2: Run** `uv run pytest core/tests api/tests worker/tests scheduler/tests -q`. Expected: FAIL (import errors for `STATE`/`call` and the new constants).

- [ ] **Step 3: Write `state.lua`.** Header `#!lua name=convertly_state`, then `local EVENTS_MAXLEN = 1000`, then the helpers from the old `*_fn.lua` files as `local function`s in dependency order (`emit` uses `EVENTS_MAXLEN` where `{{EVENTS_MAXLEN}}` was), then one `redis.register_function{function_name=..., callback=function(KEYS, ARGV) <old script body> end}` per function above, with the old header comment above it. `end_unpack` uses `EVENTS_MAXLEN` the same way. The two scripts that share the name `take_file` (helper and function) stay distinct: the helper is a Lua local, the function a registered name. No `no-writes` flags: every one of these functions writes.

- [ ] **Step 4: Switch the code.** In `scripts.py`: replace the text constants with `STATE` and the name constants above, rewrite the module docstring (libraries in `lua/`, loaded with `functions.load`, called with `functions.call`; drop the "embedded functions" paragraph). In each service file: `await redis.eval(X, len(k), *k, *a)` becomes `await call(redis, STATE, X, k, a)`, keeping whatever `int(...)`/`str(...)` wraps the result. In `worker/convertly_worker/app.py::_startup` add `await load(state.redis, STATE)` after the client is made.

- [ ] **Step 5: Run** `uv run pytest -q`. Expected: PASS, every test of the old scripts included.

- [ ] **Step 6: Commit** `refactor(be): move the shared lua scripts into the convertly_state library`.

---

### Task 3: The `convertly_api` library

**Files:**
- Create: `api/convertly_api/lua/api.lua`
- Delete: `api/convertly_api/sessions/lua/touch.lua`, `api/convertly_api/common/lua/rate_limit.lua`, `api/convertly_api/conversions/lua/{claim,complete}_idempotency.lua`, `api/convertly_api/batches/lua/create_unpacking.lua` (and the then empty `lua/` folders)
- Create: `api/convertly_api/functions.py`
- Modify: `api/convertly_api/{sessions,conversions,batches}/repository.py`, `api/convertly_api/common/ratelimit.py`, `api/convertly_api/main.py`
- Test: existing API tests of these paths; new `api/tests/test_startup.py`

**Interfaces:**
- Consumes: `Library`, `read_library`, `load`, `call` (Task 1); `STATE` (Task 2).
- Produces, in `convertly_api.functions`: `API: Final[Library] = read_library("convertly_api", "api.lua")` (name `convertly_api`) and `TOUCH = "touch"`, `RATE_LIMIT = "rate_limit"`, `CLAIM_IDEMPOTENCY = "claim_idempotency"`, `COMPLETE_IDEMPOTENCY = "complete_idempotency"`, `CREATE_UNPACKING = "create_unpacking"`.

- [ ] **Step 1: Write the failing test** `api/tests/test_startup.py::test_lifespan_loads_state_and_api_libraries`: enter the app's `lifespan` with `redis_client` and `reader_client` patched to `FakeAsyncRedis` on one `FakeServer`; afterwards `function_list()` on that server names both `convertly_state` and `convertly_api`.

- [ ] **Step 2: Run** `uv run pytest api/tests/test_startup.py -v`. Expected: FAIL (`convertly_api` not loaded).

- [ ] **Step 3: Write `api.lua`** (`#!lua name=convertly_api`, one `register_function` per function above, old bodies and comments) and `functions.py`; switch the five call sites to `call(redis, API, NAME, keys, argv)`; in `lifespan` run `await load(app.state.redis, STATE, API)` right after the client is created.

- [ ] **Step 4: Run** `uv run pytest api/tests -q`. Expected: PASS.

- [ ] **Step 5: Commit** `refactor(be): move the api lua scripts into the convertly_api library`.

---

### Task 4: The `convertly_scheduler` library

**Files:**
- Create: `scheduler/convertly_scheduler/lua/scheduler.lua`, `scheduler/convertly_scheduler/functions.py`
- Delete: `scheduler/convertly_scheduler/lua/{renew_lock,release_lock,mark_kicked,finish_batch}.lua`, `core/convertly_core/infra/lua/{advance,claim_orphan,drop_stale_running}.lua`
- Modify: `core/convertly_core/infra/scripts.py` (remove `ADVANCE`, `CLAIM_ORPHAN`, `DROP_STALE_RUNNING`, `advance_args`, `claim_orphan_args`, `drop_stale_running_args`), `scheduler/convertly_scheduler/{lock,batches,dispatcher,cleanup,recovery,main}.py`
- Test: move the `ADVANCE` and `CLAIM_ORPHAN` (and any `DROP_STALE_RUNNING`) tests from `core/tests/infra/test_scripts.py` to `scheduler/tests/test_functions.py` unchanged apart from imports and the call line; existing scheduler tests; new `scheduler/tests/test_startup.py`

**Interfaces:**
- Consumes: Task 1; `STATE` (Task 2).
- Produces, in `convertly_scheduler.functions`: `SCHEDULER: Final[Library] = read_library("convertly_scheduler", "scheduler.lua")` (name `convertly_scheduler`); `RENEW_LOCK = "renew_lock"`, `RELEASE_LOCK = "release_lock"`, `MARK_KICKED = "mark_kicked"`, `FINISH_BATCH = "finish_batch"`, `ADVANCE = "advance"`, `CLAIM_ORPHAN = "claim_orphan"`, `DROP_STALE_RUNNING = "drop_stale_running"`; and `advance_args`, `claim_orphan_args`, `drop_stale_running_args` moved from core with the same signatures.

- [ ] **Step 1: Write the failing tests.** Move the tests named above. Add `scheduler/tests/test_functions.py::test_scheduler_library_events_maxlen_matches_python` (same regex as Task 2, against `SCHEDULER.text`) and `scheduler/tests/test_startup.py::test_start_loads_state_and_scheduler_libraries`: the scheduler's startup path with its Redis patched to a `FakeAsyncRedis` (call the function in `main.py` that creates the client, or add `async def load_libraries(redis) -> None` there and test that) leaves `convertly_state` and `convertly_scheduler` in `function_list()`.

- [ ] **Step 2: Run** `uv run pytest scheduler/tests core/tests -q`. Expected: FAIL (imports from `convertly_scheduler.functions`).

- [ ] **Step 3: Write `scheduler.lua`** (`#!lua name=convertly_scheduler`, `local EVENTS_MAXLEN = 1000` for `finish_batch`, one `register_function` per function, old bodies and comments) and `functions.py`; switch every scheduler call site to `call(redis, SCHEDULER, NAME, keys, argv)`; remove the moved names from core; load `STATE, SCHEDULER` in `main.py` before the periodic jobs start.

- [ ] **Step 4: Run** `uv run pytest -q`. Expected: PASS.

- [ ] **Step 5: Commit** `refactor(be): move the scheduler lua scripts into the convertly_scheduler library`.

---

### Task 5: Remove the old path, check the libraries together, docs

**Files:**
- Modify: `core/convertly_core/infra/scripts.py` (remove `load_lua` and the `files` import if unused)
- Test: `integration_tests/test_functions.py`
- Docs: `src/backend/AGENTS.md`, `docs/info/redis-keys.md`, spec and plan status

**Interfaces:**
- Consumes: `STATE`, `API`, `SCHEDULER`, `load`.

- [ ] **Step 1: Write the test** `integration_tests/test_functions.py::test_all_libraries_load_into_one_redis`: `await load(FakeAsyncRedis(), STATE, API, SCHEDULER)` succeeds, and the three libraries' function names (from `function_list()`) have no duplicates.

- [ ] **Step 2: Remove `load_lua`.** Then `grep -rn "redis.eval(\|\.eval(\|load_lua\|_FN\b" --include=*.py src/backend --exclude-dir=.venv` and `find src/backend -name "*.lua" -not -path "*/.venv/*"`. Expected: no `eval`/`load_lua`/`_FN` hits; exactly `state.lua`, `api.lua`, `scheduler.lua` (plus the Task 1 test library).

- [ ] **Step 3: Update docs.**
  - `src/backend/AGENTS.md`, the Redis paragraph: atomic changes are Redis Functions; the rule for which library a function goes in (shared helper or more than one service → `convertly_state` in core; else the calling service's library); one `.lua` file per library with the `#!lua name=` header, helpers as `local function`s, callbacks `function(KEYS, ARGV)`; services load their libraries at startup (`functions.load`) and call through `functions.call`; the deploy rule from the spec (compatible `KEYS`/`ARGV`/return within a release, append `ARGV` only, an incompatible change takes a new function name and the old one goes a release later); function names are unique across libraries.
  - `docs/info/redis-keys.md`: every mention of a script file, `EVAL` or an embedded function, renamed to the function and its library.
  - Spec status `Approved` → `Done`, plan status `Approved` → `Done`.

- [ ] **Step 4: Run** `make check` from the repo root. Expected: all green. If Docker is available, also run `uv run pytest integration_tests -q` against the dev stack.

- [ ] **Step 5: Commit** `docs(be): document redis functions libraries` (the test and `load_lua` removal can go in the same commit as `refactor(be): drop load_lua`, if kept apart).
