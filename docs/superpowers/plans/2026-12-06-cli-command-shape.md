# Smart CLI: Command Shape, Output, Smart Errors and Help — Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-07 | 2026-12-07 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `convertly photo.jpg -t png` work without the word `convert`, generate converter options from the registry, answer every mistake with what to type, and give clear output for terminals and scripts (#39).

**Architecture:** Core gets shared lookups (`framework/catalog.py`), structured fields on `UnsupportedConversionError`, and a `plan_conversion` for dry runs. The CLI is split into a default-command group, a `convert` command that scans the line for the file and target before Click parses (so generated options apply anywhere), and small modules for options, output, suggestions, prompts and exit codes.

**Tech Stack:** Python 3.14, Click 8.5, rich-click (brings rich), questionary, Pydantic v2, pytest + `click.testing.CliRunner`.

**Spec:** `docs/superpowers/specs/2026-12-06-cli-command-shape-design.md`

## Global Constraints

- Branch `denys/feat/smart-cli`, based on `feat/api-worker-foundation`. Core modules are at `convertly_core/engine/conversion.py`, `convertly_core/framework/{models,options,progress}.py`.
- No format, alias, converter or option name hard-coded in `cli` code or help text. Everything comes from `registry`, `catalog` and converter fields.
- `cli` imports `core`; core never imports `click`, `rich` or `questionary`.
- Never prompt unless `prompts.is_interactive()` is true (stdin **and** stdout are TTYs).
- No ANSI escapes when stdout is not a TTY, with `NO_COLOR` set, or with `--no-color`.
- Output via `click.echo` or the rich console, never `print`.
- Backend style from `src/backend/AGENTS.md`: PEP 695, lazy annotations (no `from __future__`), `match`, frozen slotted dataclasses, mccabe ≤ 10, `ty` strict, ruff clean. Function-level imports are allowed (PLC0415 is off) and are how `registry` reaches `catalog` without an import cycle.
- Exit statuses: 0 converted, 1 unexpected, 2 usage/unsupported/invalid option, 3 input problem, 5 missing tool, 6 failed or timed out, 130 interrupted.
- Error JSON shape: `{"error": {"code": str, "message": str, "errors": list, "suggestions": list[str]}}` on stdout.
- Decimal size units (`kB`, `MB`, `GB`).
- Commands below run from `src/backend`. Full check before each commit: `uv run ruff check . && uv run ruff format --check . && uv run ty check && uv run pytest`.
- Commits: Conventional Commits, scope `be`, body says why, footer `Refs #39`. Never `--no-verify`.

## Review Focus

1. **`FILE` is a directory** (`convertly ./photos -t png`): a clear input error, exit 3, no traceback. Test in Task 8.
2. **Target typed with a dot or in capitals** (`-t .PNG`, `-t JPEG`): `JPEG` converts (core normalizes case and aliases); `.PNG` gets "Did you mean: png?". `suggest_format` strips a leading dot. Tests in Tasks 1 and 8.
3. **File names with spaces or non-ASCII characters** (`"my phötо.jpg"`): convert, appear correctly in the result line, and show up in missing-file suggestions. Test in Task 8.
4. **Output piped, stdin still a terminal** (`convertly photo.jpg | cat`): no picker, the script error with the target list instead. Test in Task 11.
5. **Unexpected exception inside a converter**: exit 1, one-line `Error:` message, traceback only in `--log-file`/`--verbose`. Test in Task 8.

---

### Task 1: Core catalog of formats and targets

**Files:**
- Create: `core/convertly_core/framework/catalog.py`
- Test: `core/tests/framework/test_catalog.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True, slots=True) class Target: format: str; converter: str; reason: str | None`, with a property `available: bool` (`reason is None`).
  - `targets_for(source: str) -> list[Target]`: source is a name or alias; available first, then by format name. Unknown source → `[]`.
  - `sources_for(target: str) -> list[Target]`: mirror; `Target.format` is the source.
  - `format_names() -> dict[str, str]`: every name and alias → canonical.
  - `suggest_format(text: str, n: int = 3) -> list[str]`: canonical names, deduplicated, best first; strips whitespace and a leading `.` and lowercases before matching.

- [ ] **Step 1: Write the failing tests**

```python
def test_targets_for_lists_available_first(isolated_registry, make_converter):
    registry.register(make_converter("img", {"png"}, {"jpg", "gif"}))
    registry.register(make_converter("vid", {"png"}, {"mp4"}, requires=(Module("nope_mod", extra="x"),)))
    got = catalog.targets_for("PNG")
    assert [t.format for t in got] == ["gif", "jpg", "mp4"]
    assert got[-1].reason is not None and not got[-1].available

def test_targets_for_unknown_source_is_empty():
    assert catalog.targets_for("nonsense") == []

def test_sources_for(isolated_registry, make_converter):
    registry.register(make_converter("img", {"png", "bmp"}, {"jpg"}))
    assert [t.format for t in catalog.sources_for("jpeg")] == ["bmp", "png"]

def test_format_names_include_aliases():
    names = catalog.format_names()
    assert names["jpeg"] == "jpg" and names["jpg"] == "jpg" and names["tif"] == "tiff"

@pytest.mark.parametrize(("typed", "first"), [("jepg", "jpg"), ("pnng", "png"), (".PNG", "png"), ("tifff", "tiff")])
def test_suggest_format(typed, first):
    assert catalog.suggest_format(typed)[0] == first

def test_suggest_format_dedupes_aliases():
    got = catalog.suggest_format("jpe")
    assert got.count("jpg") == 1

def test_suggest_format_nothing_close():
    assert catalog.suggest_format("zzzzzzzz") == []
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest core/tests/framework/test_catalog.py -n 0 -q`
Expected: FAIL, `ImportError: cannot import name 'catalog'`.

- [ ] **Step 3: Implement `catalog.py`**

Build `targets_for`/`sources_for` from `registry.supported()` and `registry.unavailable()`. `format_names` reads `FORMATS` (canonical name plus each class's `aliases`); do not touch the private `_lookup`. `suggest_format` uses `difflib.get_close_matches(text, format_names(), n=..., cutoff=0.6)` mapped to canonical names. An exact hit after stripping the dot (`.png`) is returned as the first suggestion.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest core/tests/framework/test_catalog.py -n 0 -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add core/convertly_core/framework/catalog.py core/tests/framework/test_catalog.py
git commit -m "feat(be): add format catalog lookups to core"
```

---

### Task 2: Structured fields on `UnsupportedConversionError`

**Files:**
- Modify: `core/convertly_core/errors.py` (`UnsupportedConversionError`)
- Modify: `core/convertly_core/framework/registry.py` (`find`, `describe`)
- Modify: `core/convertly_core/engine/conversion.py` (`_argument_error`)
- Test: `core/tests/test_errors.py`, `core/tests/framework/test_registry.py`, `core/tests/engine/test_conversion.py`

**Interfaces:**
- Consumes: `catalog.suggest_format`, `catalog.targets_for` (Task 1), imported inside functions in `registry` to avoid a cycle.
- Produces: `UnsupportedConversionError(message: str, *, source: str | None = None, target: str | None = None, possible: tuple[str, ...] = (), suggestions: tuple[str, ...] = ())`, with the same names as attributes. `code` stays `"unsupported"`.

- [ ] **Step 1: Write the failing tests**

```python
# test_errors.py
def test_unsupported_defaults_are_empty():
    err = UnsupportedConversionError("x")
    assert (err.source, err.target, err.possible, err.suggestions) == (None, None, (), ())

# test_registry.py (uses isolated_registry)
def test_find_unregistered_pair_lists_possible(make_converter):
    registry.register(make_converter("img", {"png"}, {"jpg", "gif"}))
    with pytest.raises(UnsupportedConversionError) as info:
        registry.find("png", "mp3")
    assert (info.value.source, info.value.target) == ("png", "mp3")
    assert info.value.possible == ("gif", "jpg")

def test_find_unknown_name_suggests(make_converter):
    registry.register(make_converter("img", {"png"}, {"jpg"}))
    with pytest.raises(UnsupportedConversionError) as info:
        registry.find("png", "jepg")
    assert info.value.suggestions[0] == "jpg"
    assert info.value.target is None

def test_describe_unknown_converter_suggests(make_converter):
    registry.register(make_converter("image", {"png"}, {"jpg"}))
    with pytest.raises(UnsupportedConversionError) as info:
        registry.describe("imgae")
    assert info.value.suggestions == ("image",)

# engine/test_conversion.py
def test_unknown_target_suggests(make_image):
    with pytest.raises(UnsupportedConversionError) as info:
        convert(make_image(), "jepg")
    assert info.value.suggestions[0] == "jpg"
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest core/tests/test_errors.py core/tests/framework/test_registry.py core/tests/engine/test_conversion.py -n 0 -q`
Expected: the new tests FAIL (`TypeError` on unknown keyword, missing attributes).

- [ ] **Step 3: Implement**

Add the keyword-only `__init__` to `UnsupportedConversionError`. In `registry.find`, normalize each name separately. If one does not normalize, raise with `suggestions=tuple(catalog.suggest_format(bad))`. Otherwise raise with `source`, `target` and `possible` (available targets of `source`, sorted). The existing message `"No conversion from {source} to {target}"` stays as is. `describe` suggests with `difflib.get_close_matches` over `_by_name`. `_argument_error` passes `suggestions` for the target case.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest core -q`
Expected: PASS, including the existing `test_find_unknown` message match and the API's error mapping tests (`uv run pytest api -q`).

- [ ] **Step 5: Commit**

```bash
git add core/convertly_core/errors.py core/convertly_core/framework/registry.py core/convertly_core/engine/conversion.py core/tests
git commit -m "feat(be): add structured fields to unsupported conversion errors"
```

---

### Task 3: `CheckedConversion.options` and `plan_conversion`

**Files:**
- Modify: `core/convertly_core/engine/conversion.py`
- Modify: `core/convertly_core/__init__.py` (export `ConversionPlan`, `plan_conversion`)
- Test: `core/tests/engine/test_validation.py`, new `core/tests/engine/test_plan.py`, `core/tests/test_public_api.py`

**Interfaces:**
- Produces:
  - `CheckedConversion` gains `options: dict[str, object]` = `converter.model_dump(mode="json")`, which includes defaults. A `MISSING` field is left out.
  - `@dataclass(frozen=True, slots=True) class ConversionPlan: source_format: str; target_format: str; converter: str; options: dict[str, object]; output: Path`.
  - `plan_conversion(src: Path | str, target: str, options: Mapping[str, Any] | None = None, *, out_dir: Path | str | None = None, overwrite: bool = False) -> ConversionPlan`. It raises what `convert` raises before running: `InvalidInputError`, `InputTooLargeError`, `UnsupportedConversionError`, `MissingToolError`, `InvalidOptionsError`, `OutputExistsError`. `ValidationError` never escapes.
  - Private `_output_name(src: Path, target: str, *, several: bool = False) -> str`, used by both `_execute` and `plan_conversion`.

- [ ] **Step 1: Write the failing tests**

```python
# test_validation.py
def test_checked_options_include_defaults():
    checked = validate_conversion("png", "jpg", {"quality": 80})
    assert checked.options["quality"] == 80
    assert checked.options["strip_metadata"] is True

# test_plan.py
def test_plan_names_the_real_output(make_image, tmp_path):
    src = make_image("photo.png")
    plan = plan_conversion(src, "jpg", {}, out_dir=tmp_path / "out")
    assert plan.output == tmp_path / "out" / "photo.jpg"
    assert (plan.source_format, plan.target_format, plan.converter) == ("png", "jpg", "image")
    assert not plan.output.exists()
    assert convert(src, "jpg", out_dir=tmp_path / "out").output == plan.output

def test_plan_refuses_existing_output(make_image):
    src = make_image("photo.png")
    (src.parent / "photo.jpg").write_bytes(b"x")
    with pytest.raises(OutputExistsError):
        plan_conversion(src, "jpg")
    assert plan_conversion(src, "jpg", overwrite=True).output.name == "photo.jpg"

def test_plan_checks_input_and_options(tmp_path, make_image):
    with pytest.raises(InvalidInputError):
        plan_conversion(tmp_path / "missing.png", "jpg")
    with pytest.raises(InvalidOptionsError):
        plan_conversion(make_image(), "png", {"quality": 80})
```

Add `ConversionPlan` and `plan_conversion` to the expected names in `test_public_api.py`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest core/tests/engine core/tests/test_public_api.py -n 0 -q`
Expected: FAIL (`ImportError`, `AttributeError: options`).

- [ ] **Step 3: Implement**

Reuse `_preflight`, `registry.find`, the requirement check from `validate_conversion` and `_build`. Validate the arguments the same way `convert` does: wrap them through the `validate_call` path, or reuse `_argument_error`, so a missing file becomes `InvalidInputError`. `_execute` calls `_output_name`.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest core api worker -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add core
git commit -m "feat(be): add plan_conversion and validated options to core"
```

---

### Task 4: CLI package split, default command and exit codes

**Files:**
- Modify: `cli/pyproject.toml` (`uv add --package convertly-cli rich-click questionary`)
- Create: `cli/convertly_cli/app.py`, `cli/convertly_cli/exit_codes.py`, `cli/convertly_cli/commands/__init__.py`, `cli/convertly_cli/commands/formats.py`, `cli/convertly_cli/commands/convert.py`
- Modify: `cli/convertly_cli/main.py` (becomes `from convertly_cli.app import cli`, with `__all__ = ["cli"]`)
- Test: `cli/tests/conftest.py` (move the `png` fixture and the `run` helper here), `cli/tests/test_app.py`, `cli/tests/test_formats.py` (the existing formats tests, moved), `cli/tests/test_exit_codes.py`

**Interfaces:**
- Produces:
  - `exit_codes.EXIT_CODES: dict[str, int]`: today's mapping plus `"timeout": 6`, `"usage": 2`, `"interrupted": 130`.
  - `exit_codes.MEANINGS: dict[int, str]`: the spec §5.10 table, rendered as the group epilog.
  - `exit_codes.exit_status(code: str) -> int`: unknown code → 1.
  - `app.DefaultGroup(rich_click.RichGroup)`, with `default_command = "convert"`. Its `parse_args(ctx, args)` inserts `"convert"` unless `args[0]` is a command name or one of `--help`, `-h`, `--version`. With no arguments it calls `app.no_arguments(ctx)`.
  - `app.no_arguments(ctx) -> NoReturn`: in a terminal it runs `prompts.wizard()` (Task 11; a stub that raises `NotImplementedError` until then). Otherwise it echoes the group help and exits 2.
  - `app.cli`: the group, with `--version` (`click.version_option`) and the `version`, `formats` and `convert` subcommands.
  - `commands/convert.py` keeps today's passthrough behaviour for now (`parse_extra` moves here); Task 7 replaces it.

- [ ] **Step 1: Write the failing tests**

```python
def test_short_form_converts(png):
    r = run(png, "-t", "jpg")
    assert r.exit_code == 0 and (png.parent / "photo.jpg").exists()

def test_explicit_convert_still_works(png):
    assert run("convert", png, "-t", "jpg").exit_code == 0

def test_option_first_reaches_convert(png):
    assert run("-t", "jpg", png).exit_code == 0

def test_subcommand_wins_over_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "formats").write_bytes(b"x")
    r = run("formats")
    assert r.exit_code == 0 and "png" in r.stdout

def test_no_arguments_in_a_script_prints_help_and_exits_2():
    r = run()
    assert r.exit_code == 2 and "Usage" in r.output

def test_version_flag():
    assert run("--version").stdout.strip().endswith("0.1.0")

def test_help_lists_exit_codes():
    out = run("--help").stdout
    assert "130" in out and "interrupted" in out.lower()

def test_every_core_error_code_has_an_exit_code():  # moved from test_cli.py, now against exit_codes
    ...
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest cli -n 0 -q`
Expected: the new tests FAIL (the short form gives "No such command").

- [ ] **Step 3: Implement as specified in Interfaces**

Run `uv add --package convertly-cli rich-click questionary` from `src/backend`. Delete `cli/tests/test_cli.py` once all of its tests live in the new files.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest cli -q && uv run ty check`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cli uv.lock
git commit -m "feat(be): make convert the default cli command"
```

---

### Task 5: Converter options as Click options

**Files:**
- Create: `cli/convertly_cli/options.py`
- Test: `cli/tests/test_options.py`

**Interfaces:**
- Consumes: `registry.classes()`, `Converter.model_json_schema(by_alias=False)`, `framework.options.kebab`.
- Produces:
  - `RESERVED: frozenset[str]`: `convert`'s own long option names without dashes (`to`, `output-dir`, `overwrite`, `dry-run`, `open`, `reveal`, `keep-times`, `quiet`, `verbose`, `json`, `log-file`, `no-color`, `help`).
  - `converter_options(cls: type[Converter]) -> list[click.Option]`, following the spec §5.5 table. Each option's `name` is the snake_case field name, so `ctx.params` keys match core fields. `show_default=True` unless the default is `MISSING`. Help text is the field description.
  - `takes_value(flag: str) -> bool | None`: over the union of every registered converter's options. `True` if `--flag` takes a value, `False` if it is a flag (either `--x` or `--no-x`), `None` if no converter has it.
  - `user_set(ctx: click.Context, cls: type[Converter]) -> dict[str, object]`: only params whose source is `ParameterSource.COMMANDLINE` (or `PROMPT`, used by the wizard).

- [ ] **Step 1: Write the failing tests**

```python
def test_image_options_types():
    opts = {o.name: o for o in converter_options(registry.find("png", "jpg"))}
    assert isinstance(opts["quality"].type, click.IntRange)
    assert (opts["quality"].type.min, opts["quality"].type.max) == (1, 100)
    assert opts["strip_metadata"].is_bool_flag and "--no-strip-metadata" in opts["strip_metadata"].secondary_opts
    assert opts["resize"].type is click.STRING
    assert opts["quality"].show_default is False  # MISSING default

def test_every_converter_builds_without_reserved_clash():
    for cls in registry.classes():
        names = {o.opts[0].removeprefix("--") for o in converter_options(cls)}
        assert not names & RESERVED, cls.name

def test_one_kind_per_option_name():
    kinds: dict[str, bool] = {}
    for cls in registry.classes():
        for o in converter_options(cls):
            assert kinds.setdefault(o.name, o.is_flag) == o.is_flag, o.name

def test_takes_value():
    assert takes_value("--quality") is True
    assert takes_value("--no-strip-metadata") is False
    assert takes_value("--nonsense") is None

def test_literal_becomes_choice(make_converter):  # make_converter: copy the core fixture into cli/tests/conftest.py
    cls = make_converter("m", {"png"}, {"jpg"}, fields={"mode": (Literal["fast", "small"], "fast")})
    (opt,) = converter_options(cls)
    assert isinstance(opt.type, click.Choice) and list(opt.type.choices) == ["fast", "small"]
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest cli/tests/test_options.py -n 0 -q`
Expected: FAIL, `ImportError`.

- [ ] **Step 3: Implement as specified in Interfaces**

Read types from the JSON schema (`type`, `minimum`/`maximum`, `exclusiveMinimum`/`exclusiveMaximum` → open FloatRange, `enum`), resolving `anyOf` with `null` to the non-null branch. A `default` key that is absent from the schema means `MISSING`.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest cli/tests/test_options.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cli/convertly_cli/options.py cli/tests
git commit -m "feat(be): generate click options from converter fields"
```

---

### Task 6: Output modes, result line and error rendering

**Files:**
- Create: `cli/convertly_cli/output.py`
- Test: `cli/tests/test_output.py`

**Interfaces:**
- Produces:
  - `class Mode(StrEnum): RICH, PLAIN, JSON, QUIET`.
  - `choose_mode(*, json: bool, quiet: bool, no_color: bool, isatty: bool, env: Mapping[str, str]) -> Mode`. `json` wins over `quiet`. Otherwise `QUIET` if quiet. `PLAIN` if not a TTY, `no_color` is set or `NO_COLOR` is non-empty. Otherwise `RICH`.
  - `human_size(n: int) -> str`: decimal units; bytes as an integer, larger units with one decimal below 100 and none from 100 (`999 B`, `1.2 kB`, `340 kB`, `1.2 MB`).
  - `@dataclass(frozen=True, slots=True) class Outcome: result: ConversionResult; src: Path; input_size: int; output_size: int; seconds: float; stages: dict[str, float]`.
  - `result_line(o: Outcome, mode: Mode) -> str`. RICH: `✓ photo.jpg → photo.png  1.2 MB → 340 kB (-72%)  0.4 s`. PLAIN: `photo.jpg -> photo.png  1.2 MB -> 340 kB (-72%)  0.4 s`. A positive change shows `(+12%)`. Zipped results append `, N files zipped`. Seconds use one decimal.
  - `@dataclass(frozen=True, slots=True) class Failure: code: str; message: str; errors: list[ErrorDetail]; suggestions: list[str]; hint: str | None` (`hint` is the extra human line, e.g. "photo.jpg (jpg) can become: …").
  - `class Printer` (built from `Mode`), with `success(o: Outcome, *, verbose: bool) -> None`, `plan(p: ConversionPlan) -> None`, `fail(f: Failure) -> NoReturn` (renders, then `sys.exit(exit_status(f.code))`), `note(text: str) -> None` (stderr, suppressed in JSON/QUIET).
  - `progress(mode: Mode) -> ContextManager[ProgressCallback]`: in RICH mode, a transient rich progress on stderr shown after 0.3 s. It is a spinner until a fraction strictly between 0 and 1 arrives, then a bar labelled with the stage. In every other mode it is a no-op callback. It also records stage durations for `--verbose`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(("kw", "mode"), [
    ({"json": True, "quiet": True, "isatty": True}, Mode.JSON),
    ({"quiet": True, "isatty": True}, Mode.QUIET),
    ({"isatty": False}, Mode.PLAIN),
    ({"isatty": True, "env": {"NO_COLOR": "1"}}, Mode.PLAIN),
    ({"isatty": True, "no_color": True}, Mode.PLAIN),
    ({"isatty": True}, Mode.RICH),
])
def test_choose_mode(kw, mode):
    base = {"json": False, "quiet": False, "no_color": False, "isatty": False, "env": {}}
    assert choose_mode(**(base | kw)) == mode

@pytest.mark.parametrize(("n", "text"), [(999, "999 B"), (1_200, "1.2 kB"), (340_000, "340 kB"), (1_200_000, "1.2 MB")])
def test_human_size(n, text):
    assert human_size(n) == text

def test_result_line_plain_and_rich(tmp_path):
    o = Outcome(result=ConversionResult(output=tmp_path / "photo.png", source_format="jpg", target_format="png", converter="image"),
                src=tmp_path / "photo.jpg", input_size=1_200_000, output_size=340_000, seconds=0.42, stages={})
    assert result_line(o, Mode.PLAIN) == "photo.jpg -> photo.png  1.2 MB -> 340 kB (-72%)  0.4 s"
    assert result_line(o, Mode.RICH).startswith("✓ photo.jpg → photo.png")

def test_json_failure_shape(capsys):
    with pytest.raises(SystemExit) as info:
        Printer(Mode.JSON).fail(Failure("unsupported", "unknown format 'jepg'", [], ["jpg"], None))
    assert info.value.code == 2
    body = json.loads(capsys.readouterr().out)
    assert body == {"error": {"code": "unsupported", "message": "unknown format 'jepg'", "errors": [], "suggestions": ["jpg"]}}

def test_plain_failure_has_no_escapes(capsys):
    with pytest.raises(SystemExit):
        Printer(Mode.PLAIN).fail(Failure("usage", "--to needs a format.", [], ["png"], "photo.jpg (jpg) can become: png"))
    err = capsys.readouterr().err
    assert "\x1b[" not in err and err.startswith("Error: --to needs a format.")
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest cli/tests/test_output.py -n 0 -q`
Expected: FAIL, `ImportError`.

- [ ] **Step 3: Implement as specified in Interfaces**

RICH errors use a `rich.console.Console(stderr=True)`. PLAIN errors use `click.echo(..., err=True)`. JSON goes to stdout via `click.echo(json.dumps(...))`. `errors` locations are serialized as lists.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest cli/tests/test_output.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cli/convertly_cli/output.py cli/tests/test_output.py
git commit -m "feat(be): add cli output modes and result line"
```

---

### Task 7: `convert` with the pre-scan and generated options

**Files:**
- Modify: `cli/convertly_cli/commands/convert.py` (replace the passthrough)
- Test: `cli/tests/test_convert.py`

**Interfaces:**
- Consumes: `options.converter_options`, `options.takes_value`, `options.user_set` (Task 5); `output.choose_mode`, `Printer`, `Outcome`, `progress` (Task 6); `core.convert`, `detect_format`, `registry.find`.
- Produces:
  - `@dataclass(frozen=True, slots=True) class Scan: file: str | None; target: str | None; target_given: bool` (`target_given` is True for a bare `-t`).
  - `prescan(args: list[str]) -> Scan`: handles `-t png`, `-tpng`, `--to png` and `--to=png`. It skips the value of any option whose `takes_value()` is True, or that is one of `convert`'s value options (`-o`, `--output-dir`, `--log-file`).
  - `class ConvertCommand(rich_click.RichCommand)`:
    - `parse_args` stores `ctx.meta["convertly.converter"]` (a class or None) from the scan, plus the detected source.
    - `get_params(ctx)` returns own params + `converter_options(cls)` when known.
    - When the converter is unknown, `ctx.ignore_unknown_options` and `ctx.allow_extra_args` are set, so leftovers land in `ctx.args`.
  - `TARGET_MISSING`: the `flag_value` sentinel for a bare `-t`.
  - The callback takes `file: Path` and the output flags `-q/--quiet`, `-v/--verbose`, `--json`, `--log-file`, `--no-color`. These flags come from one decorator, `output.output_options`; add it to `output.py` here.
  - Options are typed from Click and passed with `options_are_strings=False`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("args", [
    ["photo.png", "-t", "jpg", "--quality", "80"],
    ["--quality", "80", "photo.png", "-t", "jpg"],
    ["-tjpg", "photo.png", "--quality=80"],
    ["--to=jpg", "--quality", "80", "photo.png"],
])
def test_generated_option_anywhere(png, monkeypatch, args):
    monkeypatch.chdir(png.parent)
    r = run(*args)
    assert r.exit_code == 0, r.output

def test_prescan_bare_t():
    assert prescan(["photo.png", "-t"]) == Scan(file="photo.png", target=None, target_given=True)

def test_only_user_set_options_reach_core(png, monkeypatch):
    spy = Mock(wraps=convert_mod.core_convert)
    monkeypatch.setattr(convert_mod, "core_convert", spy)
    run(png, "-t", "jpg", "--no-strip-metadata")
    assert spy.call_args.kwargs["options"] == {"strip_metadata": False}  # quality (MISSING) not sent
    assert spy.call_args.kwargs["options_are_strings"] is False

def test_context_help_shows_converter_options(png):
    out = run(png, "-t", "jpg", "--help").stdout
    assert "--quality" in out and "1<=x<=100" in out.replace(" ", "")

def test_plain_result_line_when_piped(png):
    out = run(png, "-t", "jpg").stdout
    assert re.match(r"photo\.png -> photo\.jpg  \S+ \S+ -> \S+ \S+ \([+-]\d+%\)  \d+\.\d s", out)

def test_json_result_matches_conversion_result(png):
    r = run(png, "-t", "jpg", "--json")
    assert ConversionResult.model_validate_json(r.stdout).target_format == "jpg"

def test_quiet_prints_nothing(png):
    r = run(png, "-t", "jpg", "-q")
    assert r.exit_code == 0 and r.stdout == ""

def test_spaces_and_unicode_in_name(tmp_path):  # Review Focus 3
    src = tmp_path / "my phötо.png"
    Image.new("RGB", (4, 4)).save(src)
    r = run(src, "-t", "jpg")
    assert r.exit_code == 0 and "my phötо.jpg" in r.stdout
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest cli/tests/test_convert.py -n 0 -q`
Expected: FAIL (`prescan` missing; passthrough gives no `1<=x<=100` in help).

- [ ] **Step 3: Implement as specified in Interfaces**

Time the conversion with `time.perf_counter()`. Sizes come from `file.stat()` and `result.output.stat()`. The progress context from `output.progress(mode)` is passed as `progress=`.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest cli -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cli
git commit -m "feat(be): generate converter options in convert command"
```

---

### Task 8: Smart errors

**Files:**
- Create: `cli/convertly_cli/suggest.py`
- Modify: `cli/convertly_cli/commands/convert.py`, `cli/convertly_cli/app.py` (top-level handler: Ctrl+C, unexpected exceptions, Click usage errors in JSON mode)
- Test: `cli/tests/test_errors.py`

**Interfaces:**
- Consumes: `catalog.targets_for`, `catalog.suggest_format`, the structured `UnsupportedConversionError` (Tasks 1–2), `Failure` and `Printer.fail` (Task 6).
- Produces:
  - `suggest.similar_files(path: Path, n: int = 3) -> list[str]`: close matches among the names in `path.parent`, returned as paths written the way the user typed the folder.
  - `suggest.can_become(file_name: str, source: str) -> str`: `"photo.jpg (jpg) can become: bmp, gif, png, tiff"`, listing available targets only.
  - `suggest.failure_from(err: ConvertlyError, *, file_name: str | None) -> Failure`: uses the error's fields. Unsupported with `suggestions` → "unknown format 'x'. Did you mean: y?". Unsupported with `possible` → "can become" hint. `MissingToolError` → the message as is (it already names the tool and the install command).
  - `suggest.unknown_option(cls: type[Converter], typed: str) -> Failure`: code `usage`. The hint lists the converter's options.
  - In `app`: `main()` wraps `cli.main(standalone_mode=False)`. `KeyboardInterrupt` → `Interrupted.` with exit 130. `click.UsageError` → code `usage`, exit 2, rendered by the command's mode; Click's own "Did you mean" text is kept in the message. Any other `Exception` → `logger.exception` and `Error: unexpected error: <message>`, exit 1. `[project.scripts]` points at `convertly_cli.main:main`.

- [ ] **Step 1: Write the failing tests** (one per spec §5.7 row, plus Review Focus 1, 2 and 5)

```python
def test_missing_file_suggests_similar(png):
    r = run(png.with_name("photo.pgn"), "-t", "jpg")
    assert r.exit_code == 3 and "Did you mean" in r.stderr and "photo.png" in r.stderr

def test_directory_as_file(tmp_path):                              # Review Focus 1
    r = run(tmp_path, "-t", "jpg")
    assert r.exit_code == 3 and "Traceback" not in r.output

@pytest.mark.parametrize("tail", [["-t"], []])
def test_missing_target_in_script_lists_targets(png, tail):
    r = run(png, *tail)
    assert r.exit_code == 2
    assert "--to needs a format. photo.png (png) can become: bmp, gif, jpg, tiff" in r.stderr

def test_unknown_target_did_you_mean(png):
    r = run(png, "-t", "jepg")
    assert r.exit_code == 2 and "Did you mean: jpg?" in r.stderr

def test_dot_and_case_in_target(png):                              # Review Focus 2
    assert run(png, "-t", "JPEG").exit_code == 0
    assert "Did you mean: png?" in run(png, "-t", ".PNG").stderr

def test_unsupported_pair_lists_possible(png):
    r = run(png, "-t", "mp3")
    assert r.exit_code == 2 and "can become" in r.stderr

def test_missing_tool_names_it(png, monkeypatch):
    monkeypatch.setattr(ImageConverter, "requires", (Module("no_such_mod", extra="image", package="Pillow"),))
    requirements.clear_cache()
    r = run(png, "-t", "jpg")
    assert r.exit_code == 5 and "convertly-core[image]" in r.stderr

def test_unknown_option_did_you_mean(png):
    r = run(png, "-t", "jpg", "--qualty", "80")
    assert r.exit_code == 2 and "--quality" in r.stderr

def test_invalid_value_names_option(png):
    r = run(png, "-t", "png", "--quality", "80")
    assert r.exit_code == 2 and "quality only applies to jpg output" in r.stderr

def test_json_error_for_usage(png):
    r = run(png, "--json")
    body = json.loads(r.stdout)["error"]
    assert body["code"] == "usage" and "jpg" in body["suggestions"]

def test_unexpected_exception_is_one_line(png, monkeypatch):      # Review Focus 5
    monkeypatch.setattr(convert_mod, "core_convert", Mock(side_effect=RuntimeError("boom")))
    r = run(png, "-t", "jpg")
    assert r.exit_code == 1 and "boom" in r.stderr and "Traceback" not in r.stderr

def test_ctrl_c_exits_130(png, monkeypatch):
    monkeypatch.setattr(convert_mod, "core_convert", Mock(side_effect=KeyboardInterrupt))
    r = run_main(png, "-t", "jpg")  # helper calling app.main via CliRunner
    assert r.exit_code == 130 and "Interrupted." in r.stderr
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest cli/tests/test_errors.py -n 0 -q`
Expected: FAIL.

- [ ] **Step 3: Implement as specified in Interfaces**

The callback's order is input → target → options → run, and the first problem wins (spec §5.4). Leftover `ctx.args` from a lenient parse are parsed against the converter's generated options with `click.Command("convert", params=converter_options(cls)).make_context(...)`, and a `NoSuchOption` there becomes `unknown_option`.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest cli -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cli
git commit -m "feat(be): suggest fixes for cli mistakes"
```

---

### Task 9: Verbose, log file and progress

**Files:**
- Modify: `cli/convertly_cli/output.py`, `cli/convertly_cli/commands/convert.py`
- Test: `cli/tests/test_progress.py`

**Interfaces:**
- Consumes: `output.progress` (Task 6), `Converter.report_progress` through `convert(progress=...)`.
- Produces: `output.configure_logging(*, verbose: bool, log_file: Path | None) -> None`. It configures the root logger: DEBUG to stderr with `--verbose`, DEBUG to the file with `--log-file`, otherwise WARNING to stderr.

- [ ] **Step 1: Write the failing tests**

```python
def test_verbose_lists_stage_times(png):
    out = run(png, "-t", "jpg", "-v").output
    for stage in ("decode", "encode"):
        assert re.search(rf"{stage}\s+\d+\.\d s", out)

def test_log_file_gets_debug(png, tmp_path):
    log = tmp_path / "c.log"
    run(png, "-t", "jpg", "--log-file", log)
    assert log.read_text(encoding="utf-8").strip()

def test_progress_callback_records_stages():
    with progress(Mode.PLAIN) as cb:
        cb(Progress(0.0, "start")); cb(Progress(0.5, "encode")); cb(Progress(1.0, "done"))
    assert set(cb.stages) >= {"encode"}
```

The rich progress display itself is checked by hand in the final task, not by tests.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest cli/tests/test_progress.py -n 0 -q`
Expected: FAIL.

- [ ] **Step 3: Implement as specified in Interfaces**

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest cli -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cli
git commit -m "feat(be): add cli progress, verbose timing and log file"
```

---

### Task 10: `--dry-run`, `--keep-times`, `--open`, `--reveal`

**Files:**
- Modify: `cli/convertly_cli/commands/convert.py`, `cli/convertly_cli/output.py` (`Printer.plan`)
- Test: `cli/tests/test_convert_extras.py`

**Interfaces:**
- Consumes: `plan_conversion` and `ConversionPlan` (Task 3).

- [ ] **Step 1: Write the failing tests**

```python
def test_dry_run_writes_nothing_and_names_real_path(png):
    r = run(png, "-t", "jpg", "--dry-run", "--json")
    planned = Path(json.loads(r.stdout)["output"])
    assert not planned.exists()
    run(png, "-t", "jpg")
    assert planned.exists()

def test_dry_run_fails_like_real_run(png):
    png.with_suffix(".jpg").write_bytes(b"x")
    assert run(png, "-t", "jpg", "--dry-run").exit_code == 3

def test_keep_times(png):
    os.utime(png, (1_000_000_000, 1_000_000_000))
    run(png, "-t", "jpg", "--keep-times")
    assert png.with_suffix(".jpg").stat().st_mtime == 1_000_000_000

@pytest.mark.parametrize(("flag", "locate"), [("--open", False), ("--reveal", True)])
def test_open_and_reveal(png, monkeypatch, flag, locate):
    calls = []
    monkeypatch.setattr(click, "launch", lambda url, wait=False, locate=False: calls.append((url, locate)))
    run(png, "-t", "jpg", flag)
    assert calls == [(str(png.with_suffix(".jpg")), locate)]
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest cli/tests/test_convert_extras.py -n 0 -q`
Expected: FAIL (no such options).

- [ ] **Step 3: Implement**

Dry-run JSON is `dataclasses.asdict(plan)` with `output` as a string. Plain dry-run output has three lines: `converter: image`, `options: quality=80, strip_metadata=true`, `output: …/photo.jpg`.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest cli -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cli
git commit -m "feat(be): add dry run, keep times, open and reveal to convert"
```

---

### Task 11: Picker and wizard

**Files:**
- Create: `cli/convertly_cli/prompts.py`
- Modify: `cli/convertly_cli/commands/convert.py` (picker when the target is missing), `cli/convertly_cli/app.py` (replace the wizard stub)
- Test: `cli/tests/test_prompts.py`

**Interfaces:**
- Consumes: `catalog.targets_for`, `options.converter_options`.
- Produces:
  - `is_interactive() -> bool`: `sys.stdin.isatty() and sys.stdout.isatty()`.
  - `pick_target(file_name: str, source: str) -> str`: questionary `select`. Available targets come first; unavailable ones are `questionary.Choice(..., disabled=reason)`. `None` (Esc or Ctrl+C) → `raise KeyboardInterrupt`.
  - `ask_options(cls: type[Converter]) -> dict[str, object]`: a questionary `confirm` ("Change options?"), then one question per option: `confirm` for flags, `select` for choices, `text` with a validator for ranges. Only answers that differ from the default are returned.
  - `wizard() -> list[str]`: asks for a file (`questionary.path`), then a target, then options. It returns the equivalent argv (`["photo.jpg", "-t", "png", "--quality", "80"]`), which `app.no_arguments` runs through `cli.main` and then prints `Next time: convertly …` (paths quoted with `shlex.join`).

- [ ] **Step 1: Write the failing tests**

```python
def test_picker_used_when_interactive(png, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    monkeypatch.setattr(prompts, "pick_target", lambda name, source: "gif")
    r = run(png)
    assert r.exit_code == 0 and png.with_suffix(".gif").exists()

def test_no_prompt_when_stdout_piped(png, monkeypatch):            # Review Focus 4
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    picker = Mock()
    monkeypatch.setattr(prompts, "pick_target", picker)
    r = run(png)
    assert r.exit_code == 2 and not picker.called

def test_picker_disables_unavailable(monkeypatch):
    captured = {}
    monkeypatch.setattr(questionary, "select", lambda msg, choices, **k: captured.setdefault("c", choices) and Mock(ask=lambda: "jpg"))
    monkeypatch.setattr(catalog, "targets_for", lambda s: [Target("jpg", "image", None), Target("mp4", "video", "ffmpeg not found")])
    assert prompts.pick_target("a.png", "png") == "jpg"
    assert captured["c"][1].disabled == "ffmpeg not found"

def test_wizard_runs_and_teaches(png, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    monkeypatch.setattr(prompts, "wizard", lambda: [str(png), "-t", "jpg", "--quality", "80"])
    r = run()
    assert r.exit_code == 0 and "Next time: convertly" in r.output and "--quality 80" in r.output

def test_esc_in_picker_exits_130(png, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    monkeypatch.setattr(prompts, "pick_target", Mock(side_effect=KeyboardInterrupt))
    assert run_main(png).exit_code == 130
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest cli/tests/test_prompts.py -n 0 -q`
Expected: FAIL.

- [ ] **Step 3: Implement as specified in Interfaces**

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest cli -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cli
git commit -m "feat(be): add target picker and no-argument wizard"
```

---

### Task 12: Help polish, docs and a hand check

**Files:**
- Modify: `cli/convertly_cli/commands/convert.py` (examples epilog), `cli/convertly_cli/app.py` (rich-click config: converter options panel named `"<Converter> options"`, e.g. "Image options")
- Modify: `src/backend/AGENTS.md`, `docs/howto/extend-core.md`, `README.md`
- Test: `cli/tests/test_help.py`

- [ ] **Step 1: Write the failing tests**

```python
def test_convert_help_has_examples():
    out = run("convert", "--help").stdout
    assert "Examples" in out and "-t jpg" in out

def test_converter_options_in_their_own_panel(png):
    assert "Image options" in run(png, "-t", "jpg", "--help").stdout

def test_help_is_plain_when_no_color(png, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    assert "\x1b[" not in run("--help", color=True).output
```

Examples use only conversions that work today (`photo.png -t jpg --quality 85`, `-o out/`, `--dry-run`).

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest cli/tests/test_help.py -n 0 -q`
Expected: FAIL.

- [ ] **Step 3: Implement the help, then update the docs**

- `src/backend/AGENTS.md`: the CLI module table (spec §5.1). Terminal code only in `cli`; shared lookups in `convertly_core.framework.catalog`. Tests switch `prompts.is_interactive`.
- `docs/howto/extend-core.md`: option names must not clash with `convert`'s own options (`options.RESERVED`). One kind per name across converters. Field docstrings become CLI help. Bump `Updated` in its header table.
- `README.md`: the short form, `--json`, `--dry-run`, and `convertly` alone for the wizard.

- [ ] **Step 4: Run the full check and the hand check**

Run: `uv run ruff check . && uv run ruff format --check . && uv run ty check && uv run pytest`
Expected: all pass.

Hand check in a real terminal (Windows Terminal or PowerShell):
- `uv run convertly`: the wizard works with the arrow keys.
- `uv run convertly photo.png`: the picker appears.
- `uv run convertly photo.png -t jpg`: the coloured line appears. The progress display does not flicker for a small image, and appears for a large one (e.g. 6000×6000).
- `uv run convertly photo.png -t jpg | more`: plain output.

- [ ] **Step 5: Commit**

```bash
git add cli src/backend/AGENTS.md docs/howto/extend-core.md README.md
git commit -m "docs(be): document the smart cli and converter option rules"
```
