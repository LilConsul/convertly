# Redis Functions instead of EVAL

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-16 | 2026-12-18 | [yehorkarabanov](https://github.com/yehorkarabanov) |

Refs #104. The issue is the starting point, not the contract: its acceptance criteria are not binding,
and this page replaces its library table and rolling-deploy section. The first version had three
libraries and a deploy rule; the review of #128 turned it into one library whose names carry a hash
of its text (see Approaches).

## Why

Every atomic Redis operation is a Lua script that Python reads from a `.lua` file, glues shared helpers
in front of as strings (`EMIT_FN + KEEP_LISTED_FN + CANCEL_FN + load_lua(...)` in
`convertly_core/infra/scripts.py`, the API repositories and the scheduler) and sends whole with every
`redis.eval(...)`. The helper order lives in comments ("runs after emit_fn.lua"), a missing helper only
fails at run time, and the state machine of conversions and batches is spread over 43 files.

The idea: load the code into Redis once, as a [Redis Functions](https://redis.io/docs/latest/develop/programmability/functions-intro/)
library (`FUNCTION LOAD`), and call each operation by name (`FCALL`). Python still reads the `.lua`
files, but only at startup to load them; a call sends only the function name, `KEYS` and `ARGV`.
Behaviour stays the same: it is still Lua and every function is still atomic.

## Goals

- Every atomic operation runs through `FCALL`; no `redis.eval(` is left.
- No Lua is joined in Python as text the caller picks. Each helper is a `local function` declared once.
- One file per function, each documenting its `KEYS`, `ARGV` and return value; helpers grouped by what
  they touch.
- Every service loads the library at startup and recovers by itself when Redis lost it.
- A deploy needs no compatibility rule, and a full Redis never stops a service from starting.

## Non-goals

- No change to keys or key contents. What a function does stays the same; where two functions shared
  the same Lua, it becomes one helper.
- No Redis Cluster work. All keys keep going in `KEYS`, as today.

## Approaches

1. **`SCRIPT LOAD` + `EVALSHA` (`register_script`).** Stops resending the text, but the script cache is
   lost on every Redis restart, and the helpers stay glued on in Python. Rejected.
2. **A shared state library in core plus one small library per service.** The first version. Core kept
   only the shared state machine, but each service loaded and retried its own libraries, moving a
   function between libraries needed a new name, and `FUNCTION LOAD REPLACE` let an old pod that
   restarted during a deploy put its code back (the "last load wins" ping-pong). Dropped in review.
3. **One library, its names hashed.** Chosen. Every service loads the same text once; the library and
   its functions are named after a hash of that text, so two releases never collide. The cost is that
   the API's and the scheduler's few functions ship in the core wheel, as Lua files only.

## Design

### One folder per group

For Redis a library is one text that starts with `#!lua name=<library>`, and a function only sees the
`local function`s of its own text. The library lives in `convertly_core/infra/functions/lua/`, one folder
per group, in a fixed order (`GROUPS`): `common`, `events`, `files`, `conversions`, `batches`, `api`,
`scheduler`. A group's `helpers.lua` declares its helpers as `local function`s; every other file
registers one function, at the start of a line, with
`redis.register_function{function_name = '<name>', callback = function(KEYS, ARGV) ... end}` and is named
after it (`start.lua` registers `start`).

`build_library` joins the folder into the text Redis loads: the header, every group's `helpers.lua` in the
order of `GROUPS` (so a helper may call those of earlier groups), then every function file, each after a
`-- file: <group>/<file>` line, so a Redis error's line can be traced back to its file. It refuses a folder
that is not a group, a group with no Lua file, a `helpers.lua` that registers a function, a function file
that does not register exactly its own function (a commented-out registration counts too), and a name
registered twice.

| Group | Helpers | Functions |
|:--|:--|:--|
| `common` | `expire_not_before`, `set_fields` | |
| `events` | `EVENTS_MAXLEN`, `append_event`, `emit` | |
| `files` | `orphan_unreferenced`, `take_file`, `take_file_within_quota`, `live_file` | `create_upload`, `take_upload`, `release_file` |
| `conversions` | `is_active`, `holds`, `join_rotation`, `keep_listed`, `prune_active`, `finalize`, `conv_at`, `cancel` | `create_conversion`, `start`, `progress`, `succeed`, `finish`, `cancel`, `requeue`, `repend`, `set_position` |
| `batches` | `release_held`, `release_held_at`, `open_batch`, `open_batch_at`, `sources_live`, `add_items`, `end_batch` | `create_batch`, `store_unpacking`, `create_unpacked`, `release_held`, `cancel_batch`, `end_unpack`, `publish_batch`, `finish_batch` |
| `api` | | `touch`, `rate_limit`, `claim_idempotency`, `complete_idempotency` |
| `scheduler` | | `renew_lock`, `release_lock`, `mark_kicked`, `advance`, `claim_orphan`, `drop_stale_running` |

What changed in the Lua beyond the move:

- `KEYS` and `ARGV` are the callback's parameters, not globals, so the helpers that read another
  function's arguments in its layout (`conv_at`, `release_held_at`, `open_batch_at`, `sources_live`,
  `add_items`) take them as their first parameters.
- The `{{EVENTS_MAXLEN}}` placeholder becomes `local EVENTS_MAXLEN = 1000` in `events/helpers.lua`; a
  test checks it equals `EVENTS_MAXLEN` in `convertly_core.infra.functions.events`, which the API's event
  reader keeps using, and that every `XADD` goes through `append_event`.
- Copies became helpers: `finalize` is what `succeed`, `finish` and `cancel` share (status, unpin, leave
  the running set, the pending list and the active set, expire, stay listed, emit `done`); `is_active` is
  the "not finished" check; `set_fields` writes a decoded hash in one `HSET`; `orphan_unreferenced` puts a
  blob nothing references on `blobs:orphan`; `take_file` uses `expire_not_before` for the quota.
- `take_file` is no registered function any more (only tests called it): the helper stays.
- `succeed` reads its optional reuse key from a flag in `ARGV`, not from `#KEYS`.

No function gets `no-writes`: every one of them writes.

### Hashed names

The library is named `convertly_<hash>` and every function `<name>_<hash>`, where the hash is the first 8
hex digits of the SHA-256 of the joined text; `build_library` adds the suffix to each registration. Two
releases therefore never share a name: while a deploy rolls, an old service calls its own code and a new
one the new code, nothing is ever replaced (`FUNCTION LOAD` without `REPLACE`), and there is no rule about
compatible `KEYS` and `ARGV`. Callers never see the hash: `Function.name` adds it.

### Naming a function in Python

`convertly_core.infra.functions.loader` holds `Library` (its base name, hash, text and functions),
`Function`, `build_library` / `read_library`, `load`, `load_at_startup`, `call`, `call_many` and
`reload`. `convertly_core.infra.functions.LIBRARY` is the library. The Python side matches the groups:
`functions.files`, `.conversions` and `.batches` name their group's functions (`common` and `events`
hold what they share), `convertly_api.functions` names the API's and `convertly_scheduler.functions` the
scheduler's.

A `Function[**P, R]` holds its argument builder and how to read its reply:
`START: Final = LIBRARY.function("start", args=start_args, result=StartOutcome)`. It is called like an
async function, `await START(redis, conv, attempt=1, worker=w, now=now)`: the type checker checks the
arguments at every call site (`P` comes from the builder), and functions that answer with codes return an
`IntEnum` (`StartOutcome`, `ReleaseOutcome`, `CreateConversionOutcome`, `TakeUploadOutcome`,
`CreateBatchOutcome`). Every function's arguments are built in one place, next to its constant.
`Library.function` refuses a name the library does not register, at import, and a test checks that every
registered function has exactly one constant.

### Loading

- Each service loads the library with `load_at_startup`: the API in its lifespan, the worker in
  `TaskiqEvents.WORKER_STARTUP`, the scheduler before its jobs start. `load` first asks `FUNCTION LIST`
  whether Redis has the library (its name says which text it is) and loads it only when it does not;
  "already exists" from a service that loaded it in between is no error.
- `FUNCTION LOAD` is `denyoom`: under `maxmemory` + `noeviction` a full Redis refuses it. A library that
  is already there is never loaded again, so a restart with a full Redis loads nothing, and when the
  load is refused `load_at_startup` warns and goes on, as it does when Redis cannot be reached (the API
  then answers 503 as before). Functions persist with the AOF the compose files already enable.

### Calling

- `Function.__call__` and `call(redis, FUNCTION, keys, argv)` run `FCALL`. When Redis answers
  `Function not found` (an empty volume, `FUNCTION FLUSH`), `reload` loads the library again and the call
  is made once more; a second miss, or any other error, is raised. `reload` takes a per-library
  `asyncio.Lock` and checks again inside it, so callers that all miss after a flush load it once per
  process, and it logs a warning: Redis losing its functions probably lost its data too.
- `call_many(redis, FUNCTION, calls)` runs a pipeline of calls (the scheduler's `write_positions`) and
  reloads and runs them all again on a miss (setting a position twice changes nothing).
- Core has no Redis dependency, so the loader imports `redis` only under `TYPE_CHECKING` and, for the
  errors it catches, inside the functions that talk to Redis: only a caller that holds a client gets
  there. So there is no blind `except Exception`.

### Old releases

A deploy leaves the old release's library in Redis. Every cleanup interval the scheduler
(`convertly_scheduler.libraries.OldLibraries`) deletes a `convertly_<hash>` library that is not its own,
that no live worker reports (`worker:{id}.functions`, written by every heartbeat) and that it has seen for
an hour (the API reports nothing; the hour lets old API pods finish). A library deleted while an old
service still calls it costs that service one reload, and the scheduler waits another hour before
deleting it again. Libraries of other names are never touched.

### Out of memory

Functions that only delete, expire or move keys (`renew_lock`, `release_lock`, `advance`, `claim_orphan`,
`drop_stale_running`, `release_file`) carry `allow-oom`: under `maxmemory` + `noeviction` Redis refuses
any other function before it starts, where a plain `EVAL` only failed at its first growing write. Without
it the scheduler would lose its lock and stop the cleanup that frees memory.

### Tests

- `core/tests/infra/functions/test_loader.py`: the folder join, the hash, and the refusals; the loader
  (load only when missing, two releases side by side, reload after a flush with a warning, one load for
  callers that miss at once, no reload on a function's own error, one retry only, `call_many`, startup
  without Redis or with a full Redis only warns, a loaded library is never loaded again).
- `core/tests/infra/functions/test_library.py`: the behaviour of every core function (the existing tests
  of every script, as the regression suite).
- `integration_tests/test_functions.py`: Redis registers every function under its hashed name; every
  function has exactly one Python constant; exactly the six functions above carry `allow-oom`;
  `EVENTS_MAXLEN` agrees.
- `scheduler/tests/test_libraries.py`: the sweep of old releases. Each service loads the library at
  startup; `write_positions` reloads a lost library.

### Later

Left for follow-up issues: named keys in place of offsets (`KEYS[base + 2]`), `rate_limit` and the lock
without Lua, StyLua and selene for the Lua, and moving the Redis layer out of the published core.
