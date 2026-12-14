# Fast Tab Completion from a Cached Catalog — Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-10 | 2026-12-10 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Answer `convertly` tab completion from a JSON catalog before the app is imported, falling back to today's Click path whenever the answer is not certain.

**Architecture:** Core's package `__init__` becomes lazy so `convertly_core.formats` (detection) imports only the standard library. A Click-free `completion/fast.py` reads the shell's line, classifies the word under the cursor against a cached catalog (`completion/catalog.py` builds it from the Click app and the registry; `completion/cache.py` stores it per Python environment), and prints exactly what Click would. `main()` tries it first; the full path runs otherwise and refreshes the cache.

**Tech Stack:** Python 3.14 standard library (`json`, `hashlib`, `os`, `shlex`), Click 8.5 (full path and catalog building only), pytest + `CliRunner` + `subprocess`.

**Spec:** `docs/superpowers/specs/2026-12-10-cli-completion-fast-path-design.md`

## Global Constraints

- Python 3.14 style from `src/backend/AGENTS.md` (PEP 695, lazy annotations, `except A, B:`, `typing.override`, frozen slotted dataclasses, mccabe ≤ 10, strict `ty`, full ruff set). Backend commands run from `src/backend`.
- The fast path and everything it imports (`convertly_cli/main.py` at module level, `convertly_cli/completion/__init__.py`, `completion/fast.py`, `completion/cache.py`, `completion/words.py`, `convertly_cli/common/__init__.py`, `common/detection.py`, `convertly_core/__init__.py`, `convertly_core/formats/*`, `convertly_core/errors.py`) import only the standard library and each other. Never `click`, `rich`, `rich_click`, `pydantic`, `questionary`, `convertly_core.framework`, `convertly_core.engine`.
- The fast path never prints anything but a correct answer. Any doubt or exception → `answer` returns None → full path.
- Shell protocol unchanged (spec section 3): bash `type,value`; zsh `type\nvalue\nhelp` (`_` for no help, `:` escaped only when there is help); fish `type,value` or `type,value\thelp` (help newlines escaped, tabs to spaces); PowerShell `type\tvalue\thelp`. Lines joined with `\n`, one trailing `\n` (Click's `echo`).
- Cache file: `<cache dir>/completion-<schema>-<env>.json`, `<env>` = first 12 hex of SHA-256 of `sys.prefix`; cache dir = `$CONVERTLY_CACHE_DIR` if set, else `%LOCALAPPDATA%\convertly` (Windows), `~/Library/Caches/convertly` (macOS), `$XDG_CACHE_HOME/convertly` if absolute, else `~/.cache/convertly`. UTF-8, LF, atomic (`os.replace`). `SCHEMA = 1`.
- Refresh (user's decision): rebuild-and-compare at the end of a run only when `convertly_core.framework.registry` is in `sys.modules`; rewrite only on difference; never on `version` / `--help`. Rebuild budget ~20 ms (measured in Task 5).
- Commits: `perf(be): …` / `refactor(be): …` / `test(be): …` / `docs: …`, body ending `Refs #40`. Never commit the root `test*.png` files.

## Review Focus

1. A dimension option whose value the shell split into several words (`--resize 800, 600`, `--resize 800 x 600`) → the full path joins them (`join_dimensions`); the fast path falls back when any `dims` flag appears before the cursor. (Task 4 `test_dimension_option_falls_back`.)
2. A bare `-t` followed by another flag (`convertly photo.png -t --q`) → `-t` has no value (like `prescan`), so option names complete. (Task 4 parity case `"convertly photo.png -t --q"`.)
3. A cache truncated by a concurrent writer, of an older schema, or from another version → fallback, no output, no traceback. (Task 3 `test_read_rejects_bad_files`, Task 4 `test_stale_cache_falls_back`.)
4. A non-ASCII or spaced incomplete word (`"mé ph`) → byte-identical output to the full path when run as a real process. (Task 5 `test_subprocess_output_matches_full_path`.)
5. An unwritable or missing cache folder (`CONVERTLY_CACHE_DIR` pointing at a file) → a normal run still exits 0 with its normal output; Tab falls back. (Task 5 `test_unwritable_cache_is_ignored`.)

---

### Task 1: Lazy `convertly_core/__init__.py`

**Files:**
- Modify: `src/backend/core/convertly_core/__init__.py`
- Test: `src/backend/core/tests/test_package.py` (create)

**Interfaces:**
- Produces: `import convertly_core.formats` loads no third-party module; every name in `convertly_core.__all__` resolves on attribute access; `__version__` stays a plain module constant.

- [ ] **Step 1: Write the failing tests**

```python
def test_formats_import_is_standard_library_only():
    code = ("import sys, convertly_core.formats; "
            "print(sorted({m.split('.')[0] for m in sys.modules} & {'pydantic','click','rich','PIL'}))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "[]"

@pytest.mark.parametrize("name", convertly_core.__all__)
def test_every_public_name_resolves(name):
    assert getattr(convertly_core, name) is not None

def test_from_import_still_works():
    from convertly_core import Converter, convert, register
    assert callable(convert) and callable(register) and isinstance(Converter, type)
```

- [ ] **Step 2:** `uv run pytest core/tests/test_package.py` → the first test FAILS (pydantic listed).
- [ ] **Step 3:** Rewrite `__init__.py`: keep the docstring, `__version__`, `__all__`; a `_LAZY: dict[str, str]` from public name to submodule path; `def __getattr__(name: str) -> object` importing with `importlib.import_module` and caching via `globals()[name] = value`; raise `AttributeError(f"module 'convertly_core' has no attribute {name!r}")` otherwise. Re-import every name under `if TYPE_CHECKING:` for `ty`.
- [ ] **Step 4:** run the new tests, then the whole backend suite (`uv run pytest`), `uv run ruff check .`, `uv run ty check` → all green (API, worker and scheduler import from `convertly_core`).
- [ ] **Step 5: Commit** `perf(be): load convertly_core's public names lazily`.

---

### Task 2: Click-free shell protocol (`completion/words.py`)

**Files:**
- Create: `src/backend/cli/convertly_cli/completion/words.py`
- Modify: `src/backend/cli/convertly_cli/completion/powershell.py` (import `split_powershell` from `words`, re-export it)
- Modify: `src/backend/cli/convertly_cli/completion/__init__.py` (keep the docstring; remove the `bash, powershell` imports)
- Modify: `src/backend/cli/convertly_cli/completion/command.py` (add `from convertly_cli.completion import bash, powershell  # importing them registers the shells`)
- Test: `src/backend/cli/tests/completion/test_words.py`

**Interfaces:**
- Produces, in `words.py`:
  - `SHELLS = ("bash", "zsh", "fish", "powershell")` (`command.SHELLS` imports it from here).
  - `@dataclass(frozen=True, slots=True) class Item: value: str; type: str = "plain"; help: str | None = None`
  - `split_posix(line: str) -> list[str]` — a copy of Click's `split_arg_string`.
  - `split_powershell(line: str) -> list[str]` — moved unchanged.
  - `read_args(shell: str, env: Mapping[str, str]) -> tuple[list[str], str]` — `(args, incomplete)` exactly as `BashComplete`/`ZshComplete`/`FishComplete.get_completion_args` and our `PowerShellComplete.get_completion_args` compute them (copy each).
  - `format_items(shell: str, items: Sequence[Item]) -> str` — each shell's `format_completion`, joined with `\n`, plus a trailing `\n`.
- `PowerShellComplete.get_completion_args` and `format_completion` call `read_args("powershell", os.environ)` / the PowerShell formatter, so there is one copy.

- [ ] **Step 1: Write the failing tests** — parity with Click's own classes:

```python
LINES = ["convertly ", "convertly ph", 'convertly "my ph', "convertly x.png -t j",
         "convertly formats --group ", r"C:\t\convertly.exe C:\a\b.png -t "]

@pytest.mark.parametrize("line", LINES)
@pytest.mark.parametrize("shell", ["bash", "zsh", "fish", "powershell"])
def test_read_args_matches_click(shell, line):
    env = env_for(shell, line)          # helper: COMP_WORDS/COMP_CWORD the way each script sets them
    cls = get_completion_class(shell)
    assert read_args(shell, env) == with_env(env, lambda: cls(cli, {}, "convertly", "_X").get_completion_args())

@pytest.mark.parametrize("shell", ["bash", "zsh", "fish", "powershell"])
def test_format_items_matches_click(shell):
    items = [Item("jpg", help="image"), Item("a:b", help="x\ty\nz"), Item("png"), Item("", "file")]
    cls = get_completion_class(shell)(cli, {}, "convertly", "_X")
    expected = "\n".join(cls.format_completion(CompletionItem(i.value, type=i.type, help=i.help)) for i in items) + "\n"
    assert format_items(shell, items) == expected

def test_words_imports_no_click():
    # subprocess: import convertly_cli.completion.words; assert "click" not in sys.modules
```

`env_for(shell, line)` and `with_env(env, fn)` go in `cli/tests/completion/conftest.py` (Task 4 and 5 reuse them): bash/zsh set `COMP_WORDS=line` and `COMP_CWORD=<index of the last word, or len(words) if the line ends in a space>`; fish sets `COMP_WORDS=line`, `COMP_CWORD=<the incomplete word>`; PowerShell sets only `COMP_WORDS=line`.

- [ ] **Step 2:** run → FAIL (module missing).
- [ ] **Step 3:** implement `words.py`; move `split_powershell`; move shell registration into `command.py`; `completion/__init__.py` imports nothing.
- [ ] **Step 4:** `uv run pytest cli/tests` (all completion tests still pass: registration still happens because `app.py` imports `completion.command`), ruff, ty → green.
- [ ] **Step 5: Commit** `refactor(be): move the completion shell protocol into a click-free module`.

---

### Task 3: Cache file and catalog

**Files:**
- Create: `src/backend/cli/convertly_cli/completion/cache.py` (standard library only)
- Create: `src/backend/cli/convertly_cli/completion/catalog.py` (Click and registry allowed)
- Test: `src/backend/cli/tests/completion/test_catalog.py`
- Modify: `src/backend/cli/tests/completion/conftest.py` (autouse: `monkeypatch.setenv("CONVERTLY_CACHE_DIR", str(tmp_path / "cache"))`)

**Interfaces:**
- Produces, in `cache.py`:
  - `SCHEMA = 1`
  - `cache_dir(env: Mapping[str, str] = os.environ) -> Path` (rules in Global Constraints)
  - `cache_path(env: Mapping[str, str] = os.environ) -> Path`
  - `read(env=os.environ) -> dict[str, object] | None` — None when missing, not JSON, not a dict, `schema` ≠ `SCHEMA`, or `version` ≠ `convertly_core.__version__`.
  - `write(data: dict[str, object], env=os.environ) -> None` — atomic; raises `OSError`.
- Produces, in `catalog.py`:
  - `build(root: click.Group) -> dict[str, object]` — the spec 5.2 shape: `schema`, `version`, `commands` (per command: `options` = `{flag: {"value": bool, "optional": bool, "dims": bool, "help": str | None}}` for primary and secondary names; `subcommands` for groups with short help), `group_options`, `command_help` (`get_short_help_str()`), `targets` (available, with converter), `all_targets`, `pairs` (all registered, availability ignored), `converters` (per converter: its options in the same shape plus `choices: list[str] | None`, generated with `convert.options.converter_options`), `categories`, `converter_names`. `optional` is True for `-t/--to` (`flag_value` set, not a flag); `dims` marks dimension options.
  - `refresh(root: click.Group, env=os.environ) -> bool` — builds, compares with the file's parsed content, writes only on difference; returns whether it wrote; swallows `OSError` (DEBUG log) and returns False.

- [ ] **Step 1: Write the failing tests**

```python
def test_cache_path_is_per_environment(monkeypatch, tmp_path):
    a = cache_path({"CONVERTLY_CACHE_DIR": str(tmp_path)})
    monkeypatch.setattr(sys, "prefix", "/other/env")
    assert cache_path({"CONVERTLY_CACHE_DIR": str(tmp_path)}) != a
    assert a.name.startswith(f"completion-{SCHEMA}-")

@pytest.mark.parametrize(("env", "windows", "expected"), [...])   # LOCALAPPDATA, XDG absolute/relative, ~/.cache
def test_cache_dir_rules(...): ...

def test_write_then_read_round_trips(): ...
@pytest.mark.parametrize("content", ["", "{", "[]", '{"schema": 0, "version": "0.1.0"}', '{"schema": 1, "version": "9.9"}'])
def test_read_rejects_bad_files(content): ...   # read() is None

def test_build_lists_converter_options_and_targets():
    data = catalog.build(cli)
    assert data["targets"]["md"] == [["html", "fakedoc"], ["pdf", "fakedoc"]]
    assert "--quality" in {f for o in data["converters"]["image"]["options"] for f in o["opts"]}
    assert data["commands"]["convert"]["options"]["-t"] == {"value": True, "optional": True, "dims": False, "help": ANY}

def test_refresh_writes_only_on_change(make_converter):
    assert catalog.refresh(cli) is True
    assert catalog.refresh(cli) is False
    registry.register(make_converter("later", {"txt"}, {"pdf"}))
    assert catalog.refresh(cli) is True
    assert "later" in cache.read()["converter_names"]

def test_refresh_ignores_unwritable_folder(monkeypatch, tmp_path):
    (tmp_path / "f").write_text("x"); monkeypatch.setenv("CONVERTLY_CACHE_DIR", str(tmp_path / "f"))
    assert catalog.refresh(cli) is False
```

- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** implement both modules. Walk params with `command.get_params(click.Context(command))` so help options are included.
- [ ] **Step 4:** completion tests, ruff, ty → green.
- [ ] **Step 5: Commit** `perf(be): build and cache the completion catalog`.

---

### Task 4: The fast answer (`completion/fast.py`)

**Files:**
- Create: `src/backend/cli/convertly_cli/completion/fast.py`
- Test: `src/backend/cli/tests/completion/test_fast.py`

**Interfaces:**
- Consumes: `words.read_args`, `words.format_items`, `words.Item`, `cache.read`, `common.detection.detect_source`, `convertly_core.formats.FORMATS` / `CATEGORIES`.
- Produces: `answer(instruction: str, env: Mapping[str, str]) -> str | None` — the exact text to print, or None. Wraps everything in `try/except Exception: return None` (`# noqa: BLE001`, process boundary).

Behaviour is spec 5.3–5.4. The parser, for the steps the spec does not spell out:
- word 0 completed → subcommands (help from `command_help`) and `Item(incomplete, "file")` unless `incomplete` starts with `-` (then `group_options` names that match, Click's rule). Group options before the command (`--version`) → None.
- command = word 0 if it is in `commands`, else `convert`; `completion` then reads word 1 as its subcommand.
- Walk the command's words: `--` anywhere → None; a `dims` flag → None; `--flag=value` forms in completed words are skipped like `prescan` does; an `optional` flag takes the next word only if it does not start with `-`; an unknown option-like word → None (the full path reports or tolerates it). First plain word = positional.
- For `convert`, once positional FILE and `--to` value are known, `pairs[detect_source(FILE)][target]` adds that converter's options to the command's.
- Option-name completion happens only when `incomplete` is non-empty and `not incomplete[0].isalnum()`, lists primary then secondary names in declaration order, and skips options already given (not `multiple`).
- Value contexts and their answers: the table in spec 5.4. Name lists are filtered like `values._matching` (sorted, `startswith(incomplete.lower())`); choices like Click's `Choice.shell_complete` (case-sensitive `startswith`).

- [ ] **Step 1: Write the failing tests**

```python
CASES = [
    "convertly ", "convertly fo", "convertly --", "convertly ph",
    "convertly photo.png -t ", "convertly photo.png -t j", "convertly photo.png --to ",
    "convertly convert photo.png -t ", "convertly -t ", "convertly missing.png -t ",
    "convertly empty.png -t ", "convertly deep.json -t ", '"my photo.png" -t ',
    "convertly photo.png -t jpg --q", "convertly photo.png -t --q", "convertly photo.png -t jpg --",
    "convertly photo.png -t jpg --fit ",           # a Choice option, if the image converter has one; else pick one from the catalog
    "convertly formats ", "convertly formats im", "convertly formats --from ", "convertly formats --to j",
    "convertly formats --group ", "convertly formats --converter ",
    "convertly completion ", "convertly completion show ", "convertly completion install p",
    "convertly photo.png -o ", "convertly photo.png --log-file ",
]

@pytest.mark.parametrize("shell", ["bash", "zsh", "fish", "powershell"])
@pytest.mark.parametrize("line", CASES)
def test_fast_matches_full_path(line, shell, files):      # `files`: photo.png, my photo.png, empty.png, deep.json in cwd
    catalog.refresh(cli)
    fast = answer(f"{shell}_complete", env_for(shell, line))
    full = full_output(shell, line)                       # CliRunner on `cli` with the same env
    assert fast is None or fast == full
    if line in MUST_ANSWER:                                # every case except the fallback ones below
        assert fast is not None

def test_dimension_option_falls_back(): answer(...) for "convertly photo.png -t jpg --resize 800, " is None
def test_end_of_options_falls_back(): "convertly -- photo.png -t " → None
def test_stale_cache_falls_back(): write a cache with version "0.0.0" → None
def test_missing_cache_falls_back(): no file → None
def test_source_instruction_falls_back(): answer("bash_source", env) is None
def test_any_error_falls_back(monkeypatch): make cache.read raise RuntimeError → None
```

`MUST_ANSWER` is every case in `CASES`; the fallbacks are tested separately. If a case cannot match the full path exactly, it moves to an explicit `FALLBACK_CASES` list with a comment saying why, and the fast path must return None for it.

- [ ] **Step 2:** run → FAIL (module missing).
- [ ] **Step 3:** implement `fast.py`, keeping each context in its own small function (mccabe ≤ 10).
- [ ] **Step 4:** completion tests, ruff, ty → green.
- [ ] **Step 5: Commit** `perf(be): answer completion from the cached catalog`.

---

### Task 5: Wire the entry point and refresh

**Files:**
- Modify: `src/backend/cli/convertly_cli/main.py`
- Modify: `src/backend/cli/convertly_cli/app.py` (`main`'s `finally`)
- Modify: `src/backend/cli/tests/conftest.py` and any test importing `cli` from `convertly_cli.main` (keep working via `__getattr__`)
- Test: `src/backend/cli/tests/completion/test_entry.py`

**Interfaces:**
- Produces: `convertly_cli.main.main(args: list[str] | None = None) -> None`: when `args is None` and `_CONVERTLY_COMPLETE` is set, `fast.answer(...)`; on text, `sys.stdout.write(text)`, `sys.stdout.flush()`, `sys.exit(0)`. Otherwise import `convertly_cli.app` and call its `main(args)`. Module `__getattr__("cli")` returns `convertly_cli.app.cli`.
- `app.main`'s `finally`: after `close_logging()`, if `"convertly_core.framework.registry" in sys.modules`, `catalog.refresh(cli)`. This covers the full completion path too (Click exits with `SystemExit` through the `finally`).

- [ ] **Step 1: Write the failing tests** (subprocesses run `sys.executable -c "from convertly_cli.main import main; main()"` with `CONVERTLY_CACHE_DIR` in `tmp_path`):

```python
def test_fast_completion_imports_nothing_heavy(...):
    # warm the cache, then run with _CONVERTLY_COMPLETE=bash_complete and a wrapper printing sorted(sys.modules) at exit
    assert not {"click", "rich", "rich_click", "pydantic", "questionary"} & top_level_modules
    assert not any(m.startswith(("convertly_core.framework", "convertly_core.engine")) for m in modules)

def test_subprocess_output_matches_full_path(...):     # bash and powershell, lines incl. '"mé ph' and 'photo.png -t '
    assert fast_run.stdout == full_run.stdout         # full_run: same env with no cache folder (fallback)

def test_first_completion_writes_the_cache(...):       # empty cache dir → one Tab → file exists
def test_version_run_does_not_touch_the_cache(...):
def test_formats_run_refreshes_a_stale_catalog(...):  # edit the file's catalog by hand → `convertly formats` → rewritten
def test_unwritable_cache_is_ignored(...):            # CONVERTLY_CACHE_DIR is a file: `formats` exits 0, Tab output equals full path
def test_fast_completion_is_faster(...):             # warm: median of 3 fast runs < 1 s and < median of 3 full runs
def test_refresh_cost_is_small():                    # in-process, registry loaded: median of 5 `catalog.refresh(cli)` (no write) < 0.05 s
```

- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** implement `main.py` and the `finally` hook.
- [ ] **Step 4:** the whole backend suite, ruff, ty → green. Record the measured refresh time in the commit body (spec target ~20 ms).
- [ ] **Step 5: Commit** `perf(be): answer tab completion before importing the app`.

---

### Task 6: Docs and manual timings

**Files:**
- Modify: `src/backend/AGENTS.md` (CLI module table rows for `completion/words.py`, `cache.py`, `catalog.py`, `fast.py`; the rule "`main.py`, `completion/__init__.py`, `fast.py`, `cache.py`, `words.py`, `common/detection.py` and core's `__init__`/`formats` import only the standard library"; core's lazy `__init__`)
- Modify: `README.md` (under `completion install`: Tab answers from a cache that refreshes on the next `convert`/`formats` run; under WSL, install from a Linux disk)
- Modify: `docs/superpowers/specs/2026-12-08-cli-discovery-design.md` 5.7 (one line pointing to the fast-path spec)

- [ ] **Step 1:** edit the three files.
- [ ] **Step 2:** `make lint-be typecheck-be test-be` from the repo root → green.
- [ ] **Step 3: Manual timings (record in the PR):** with the worktree's `.venv`, time five `convertly photo.png -t <Tab>` requests before (`git stash` not needed: run with `CONVERTLY_CACHE_DIR` pointing at an empty folder each time, which forces the full path) and after (warm cache), in PowerShell 7 and in WSL bash. Check Tab by hand in PowerShell 7 and Git Bash.
- [ ] **Step 4: Commit** `docs: describe the completion cache`.
