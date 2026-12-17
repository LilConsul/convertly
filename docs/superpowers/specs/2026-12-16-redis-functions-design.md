# Redis Functions instead of EVAL

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-16 | 2026-12-17 | [yehorkarabanov](https://github.com/yehorkarabanov) |

Refs #104. The issue is the starting point, not the contract: its acceptance criteria are not binding,
and this page replaces its library table and rolling-deploy section.

## Why

Every atomic Redis operation is a Lua script that Python reads from a `.lua` file, glues shared helpers
in front of as strings (`EMIT_FN + KEEP_LISTED_FN + CANCEL_FN + load_lua(...)` in
`convertly_core/infra/scripts.py`, the API repositories and the scheduler) and sends whole with every
`redis.eval(...)`. The helper order lives in comments ("runs after emit_fn.lua"), a missing helper only
fails at run time, and the state machine of conversions and batches is spread over 43 files.

The idea: load the code into Redis once, as [Redis Functions](https://redis.io/docs/latest/develop/programmability/functions-intro/)
libraries (`FUNCTION LOAD`), and call each operation by name (`FCALL`). Python still reads the `.lua`
files, but only at startup to load them; a call sends only the function name, `KEYS` and `ARGV`.
Behaviour stays the same: it is still Lua and every function is still atomic.

## Goals

- Every atomic operation runs through `FCALL`; no `redis.eval(` is left.
- No Lua is joined in Python. Each helper is a `local function` declared once, inside its library.
- Three libraries, one folder each: the shared helpers in `helpers.lua`, then one `.lua` file per function,
  each documenting its `KEYS`, `ARGV` and return value.
- Every service loads the libraries it calls at startup and recovers by itself when Redis lost them.

## Non-goals

- No change to keys, key contents, what a function does or what it returns.
- No change to the argument builders (`start_args`, `finish_args`, ...).
- No Redis Cluster work. All keys keep going in `KEYS`, as today.

## Anti-goals

- Core must not grow service concerns (API rate limits, sessions, the scheduler lock): `convertly-core`
  is published to PyPI.
- No Lua templating or string assembly in Python in place of the old concatenation.

## Approaches

1. **`SCRIPT LOAD` + `EVALSHA` (`register_script`).** Stops resending the text, but the script cache is
   lost on every Redis restart, and the helpers stay glued on in Python. Rejected.
2. **One library with everything.** One file and one load, but core would carry the API's rate limit,
   sessions and the scheduler lock, and every service would carry code it never calls. Rejected.
3. **A shared state library in core plus one small library per service.** Chosen: no helper is
   duplicated (a library cannot call another library's local functions, and the helpers are used all
   over the state transitions), and core keeps only the shared state machine.

## Design

### Which library a function goes in

A function goes in `convertly_state` (core) when it uses a shared helper (`emit`, `append_event`,
`holds`, `take_file`, `keep_listed`, `join_rotation`, `cancel`, `release_held`, `open_batch`,
`add_items`, `end_batch`, ...) or when more than one service calls it. Every other function stays with
the one service that calls it.

| Library | File | Loaded by | Functions |
|:--|:--|:--|:--|
| `convertly_state` | `core/convertly_core/infra/lua/convertly_state/` | API, worker, scheduler | `take_file`, `release_file`, `take_upload`, `create_upload`, `create_conversion`, `start`, `progress`, `succeed`, `finish`, `cancel`, `cancel_batch`, `requeue`, `repend`, `set_position`, `release_held`, `create_batch`, `store_unpacking`, `create_unpacked`, `end_unpack`, `publish_batch`, `finish_batch` |
| `convertly_api` | `api/convertly_api/lua/convertly_api/` | API | `touch`, `rate_limit`, `claim_idempotency`, `complete_idempotency` |
| `convertly_scheduler` | `scheduler/convertly_scheduler/lua/convertly_scheduler/` | scheduler | `renew_lock`, `release_lock`, `mark_kicked`, `advance`, `claim_orphan`, `drop_stale_running` |

`create_conversion`, `create_upload` and `cancel_batch` (only the API calls them) and `set_position`,
`publish_batch` and `finish_batch` (only the scheduler) are in core because they use a shared helper.
The other way round, `advance`, `claim_orphan` and `drop_stale_running` leave core for the scheduler:
only it calls them and they use no helper (their argument builders move with them). Function names are
global across all libraries in Redis, so they stay unique across the three folders.

### One folder per library

For Redis a library is one text that starts with `#!lua name=<library>`, and a function only sees the
`local function`s of its own text. So a library lives in a folder named after it: `helpers.lua` declares
the shared helpers as `local function`s in dependency order, and every other file registers one function
with `redis.register_function{function_name=..., callback=function(KEYS, ARGV) ... end}` and is named
after it (`start.lua` registers `start`). `read_library` joins the folder into the text Redis loads: the
header, `helpers.lua`, then the function files in name order, each after a `-- file: <name>` line, so a
Redis error's line can be traced back to its file. It refuses a folder with no function file, a
`helpers.lua` that registers a function, and a function file that does not register exactly its own
function. Unlike the old concatenation, this join is the same for every function: each one sees every
helper, the only order that matters is inside `helpers.lua`, and nothing is picked per function.

The body and the doc comment of each old script move in unchanged (a script compared token for token
with its function matches). Two kinds of change only:

- `KEYS` and `ARGV` are the callback's parameters, not globals, so the helpers that read another
  function's arguments in its layout (`cancel_at`, `release_held_at`, `open_batch_at`, `sources_live`,
  `add_items`) take them as their first parameters.
- The `{{EVENTS_MAXLEN}}` placeholder becomes `local EVENTS_MAXLEN = 1000` in `convertly_state`'s
  `helpers.lua`, the only library that emits; a test checks it equals `EVENTS_MAXLEN` in `scripts.py`, which the API's event
  reader keeps using, and that every `XADD` goes through `append_event`.

The API keeps its domain folders for Python, but its Lua becomes the one library folder
`convertly_api/lua/convertly_api/` (one library per domain would be four libraries of one or two
functions).

No function gets `no-writes`: every one of them writes.

### Naming a function in Python

`convertly_core.infra.functions` holds `Library` (its name and the joined text), `Function` (a library
and a function name), `build_library` / `read_library`, `load`, `load_at_startup` and `call`. Each module that
owns a library names its functions as `Function`s: `START: Final = STATE.function("start")`.
`Library.function` refuses a name the library does not register, so a constant that points at the
wrong library, or at a function that was renamed, fails at import, and a caller never has to say which
library to reload.

### Loading

- Each service loads its libraries with `load_at_startup` (`FUNCTION LOAD REPLACE` for each): the API
  `STATE` + `API` in its lifespan, the worker `STATE` in `TaskiqEvents.WORKER_STARTUP`, the scheduler
  `STATE` + `SCHEDULER` before its jobs start. When Redis cannot be reached then, it logs a warning and
  goes on, so the API still starts and answers 503 as before.
- Loading is atomic, and the text is the same in every service of one release, so the order services
  start in does not matter. Functions persist with the AOF the compose files already enable.

### Calling

- `call(redis, FUNCTION, keys, argv)` runs `FCALL`. When Redis answers `Function not found` (an empty
  volume, `FUNCTION FLUSH`), it loads the function's library again and retries once. A second miss, or
  any other error, is raised.
- Core has no Redis dependency, so `functions.py` imports `redis` only under `TYPE_CHECKING` and, for
  `ResponseError` and the connection errors, inside `call` and `load_at_startup`: only a caller that
  holds a client gets there. So there is no blind `except Exception`.
- A pipeline cannot go through `call`: the scheduler's `write_positions` catches the miss around its
  pipeline, loads the library and sets the positions again (setting one twice changes nothing).
- The async tests call through `call`, which loads the library on first use; the sync core tests load
  `STATE` in their fixture and run `fcall(FUNCTION.name, ...)`. The existing tests of every script stay
  the regression suite; only the line that runs a script changes.

### Deploys

`FUNCTION LOAD REPLACE` means the last service to load wins. Within one release every service loads the
same text. During a deploy, an old container that restarts after a new one puts the old code back until a
new one loads again. The stack is deployed with compose all at once, so this window is short, and the rule
is:

- A change to a function's `KEYS`, `ARGV` or return value stays backward compatible within one release:
  add `ARGV` only at the end with a default for when it is missing, never reorder or remove.
- A change that cannot be compatible gets a new function name (`start2`), and the old name is removed one
  release later.
- Moving a function to another library also gets a new name: `REPLACE` only replaces the library of the
  same name, so the old library still holds the name and loading the new one fails.
- Functions that only delete, expire or move keys (`renew_lock`, `release_lock`, `advance`, `claim_orphan`,
  `drop_stale_running`, `release_file`) carry `allow-oom`: under `maxmemory` + `noeviction` Redis refuses
  any other function before it starts, where a plain `EVAL` only failed at its first growing write.
  Without it the scheduler would lose its lock and stop the cleanup that frees memory.

The rule is in `src/backend/AGENTS.md`. Versioned library and function names (`convertly_state_v2`,
`v2_start`), with a check of the stored code at startup, were considered and left for later: they rule
out the downgrade but make every Lua edit bump a version.

### Tests

- `core/tests/infra/test_functions.py`: the folder join and its refusals, the loader (reload after a
  flush, no reload on a function's own error, one retry only, an unregistered name refused, startup
  without Redis only warns).
- `integration_tests/test_functions.py`: all three libraries load into one Redis; each library registers
  exactly what Python reads from it; names are unique; exactly the six functions above carry
  `allow-oom`; `EVENTS_MAXLEN` agrees.
- Each service loads its libraries at startup; `write_positions` reloads a lost library.
