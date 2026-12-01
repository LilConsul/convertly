# Backend

uv workspace, Python 3.14 only (`requires-python = "==3.14.*"`). Read this before writing backend code.

## Layout

| Member   | Package            | What belongs here                                                                     |
| -------- | ------------------ | ------------------------------------------------------------------------------------- |
| `core`   | `convertly_core`   | Conversion logic, the format registry, settings. Pure Python, **no web/queue deps**.  |
| `cli`    | `convertly_cli`    | Typer app (`convertly`). Thin: parse args, call `core`, print.                        |
| `api`    | `convertly_api`    | FastAPI app: upload, job status, download. Never converts in the request.             |
| `worker` | `convertly_worker` | Runs conversions off the queue (taskiq + Redis, coming). The only place for CPU work. |

Dependencies point **one way**: `cli`, `api` and `worker` depend on `core`; `core` imports none of them, and they never import each other. Settings live in `convertly_core.settings` (`from convertly_core.settings import settings`). Add new ones there and to the root `.env.example`.

Everything the API, worker and scheduler keep in Redis (key names, types, who writes and reads them, lifetimes) is in [`docs/info/redis-keys.md`](../../docs/info/redis-keys.md). Use those keys, and update that file in the same PR when you add or change one.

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

- Routes go on `api_router` in `routers.py`, which carries the `/api` prefix and is the only router `main.py` includes. All routes live under `/api` (nginx and the Vite dev proxy pass the prefix through unchanged); the docs are at `/api/docs`.
- Endpoints are `async def`, typed with a response model (`-> JobOut` or `response_model=`), and never return raw dicts in new code.
- Dependencies use `Annotated`: `type SettingsDep = Annotated[Settings, Depends(get_settings)]`, then `def f(settings: SettingsDep)`. Reuse these aliases rather than repeating `Depends(...)`.
- The OpenAPI schema is part of the contract with the frontend. It is exported to `docs/openapi.json` (`python -m convertly_api.export_openapi`), and the frontend types are generated from it. The pre-commit hooks regenerate both when `api/` or `core/` changes; stage the regenerated files with your change. `make api-types` does it by hand.
- Request and response schemas are Pydantic models named `...In` / `...Out`. Validate size and type limits from `settings` before accepting an upload.
- Raise `HTTPException` (or a registered domain exception handler) with a clear `detail`. Never leak a stack trace or file-system paths to the client.

## Errors and logging

- Raise specific exceptions with the message inline: `raise ValueError(f"...")`. Chain with `from err`, or use `from None` when the cause is noise.
- `core` raises plain exceptions (`ValueError`, or custom ones subclassing a `ConvertlyError`). Mapping them to HTTP codes or CLI exit codes is the job of `api` and `cli`.
- No blind `except Exception`, except at a process boundary (worker task loop, CLI entry point), and there you log with `logger.exception(...)`.
- Logging: `logger = logging.getLogger(__name__)` per module. Configure logging only in entry points, from `settings.log_level`. f-strings in log calls are allowed. Never `print`, except in CLI output via `typer.echo`.

## Tests

- Tests sit in each member's `tests/` folder (`core/tests/test_registry.py`), are plain functions named `test_*`, and use pytest fixtures and `parametrize`. No unittest classes.
- They run in parallel with xdist, so every test must be independent. Use `tmp_path` for files and `monkeypatch` for env vars. The autouse fixtures in `conftest.py` reset the cached settings and the `CONVERTLY_*` environment after each test; a test that registers converters uses the `isolated_registry` fixture.
- Build settings in tests with `Settings(_env_file=None)` so a local `.env` never leaks in.
- API: `fastapi.testclient.TestClient(app)`. CLI: `typer.testing.CliRunner`.
- Mark tests that need real system tools with `@pytest.mark.integration`, and slow ones with `@pytest.mark.slow`. Unknown markers fail (`--strict-markers`).

## Adding a converter

Follow [`docs/howto/extend-core.md`](../../docs/howto/extend-core.md): a converter is a Pydantic `Converter` subclass in `core/convertly_core/converters/`, decorated with `@register`, whose fields are its options. In short:

1. Declare `name`, `sources`, `targets` (canonical format names) and any `requires` (`Module`, `Program`), then implement `_convert(src, target, work_dir)`.
2. Import the module in `converters/__init__.py`.
3. Call external programs with `subprocess.run([...], check=True)`, an argument list with no shell, and a timeout. Add a Python library with `uv add --package convertly-core <lib>`.
4. Add system packages (ffmpeg, LibreOffice, ...) to `worker/Dockerfile` only. The API image must stay slim.
5. Test with tiny generated fixture files; tests that run a real tool are `integration`-marked.
6. Check that `convertly formats` and `GET /api/formats` list the new pair.
