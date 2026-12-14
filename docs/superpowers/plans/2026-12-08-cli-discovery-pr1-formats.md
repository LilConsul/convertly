# CLI Discovery PR 1: Format Categories, Catalog Lookups, `formats` Command — Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-09 | 2026-12-09 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every format a category, add the public catalog shape and query resolution to core, and rewrite `convertly formats` into the searchable table from issue #40.

**Architecture:** Core (`formats/base.py`, `framework/catalog.py`) owns categories, the Pydantic catalog models (the public JSON shape that PR 3's API reuses), `resolve(query)` and `converter_options(name)`. The CLI's `formats/` folder splits into a selection step (query or flags → which rows and converters to show) and a renderer (table, options tables, missing tools, JSON). No format, category, converter or option name is written by hand anywhere.

**Tech Stack:** Python 3.14, Pydantic v2, Click + rich-click, rich, pytest + `click.testing.CliRunner`.

**Spec:** `docs/superpowers/specs/2026-12-08-cli-discovery-design.md` (sections 5.1–5.4, 7, 8 for PR 1). PRs 2 (completion) and 3 (worker availability, API, frontend) get their own plans.

## Global Constraints

- Python 3.14 style from `src/backend/AGENTS.md`: PEP 695, lazy annotations (no `from __future__`), `except A, B:`, `match`, `typing.override`, frozen slotted dataclasses internally, Pydantic models at boundaries, mccabe ≤ 10, strict `ty`, the full ruff rule set.
- `cli` imports `core`, never the reverse. Core imports no terminal library and never touches the file system in `resolve`.
- Output only through `click.echo` or a rich `Console`; never `print`.
- Same-format pairs (jpg→jpg) stay in all data (`targets`, `--json`, `sources_for`); only the human table hides them.
- Exit statuses come from `EXIT_CODES` (`usage` → 2, `invalid_input` → 3). No new codes.
- JSON errors use the existing `Failure` / `Printer.fail` object: `{"error": {"code", "message", "errors", "suggestions"}}`.
- Plain mode (not a TTY, `NO_COLOR`, `--no-color`) never relies on colour: unavailability shows as `*` and a `(reason)` suffix.
- Run backend commands from `src/backend`: `uv run pytest <path> -n 0`, `uv run ruff check --fix . && uv run ruff format .`, `uv run ty check`.
- Commits: Conventional Commits, `feat(be): …` / `test(be): …` / `docs: …`, ending with `Refs #40`.

## Review Focus

1. A query that looks like a path but is not an existing file (`formats photos/x.png`, `formats ./missing.png`) → falls through to `resolve`, no match, exit 2 naming the typed text; never a traceback. (Task 5, `test_query_path_that_does_not_exist_is_no_match`.)
2. Case and spaces in queries and flag values (`formats " JPEG "`, `--group VIDEO`, `--from Tif`) → resolve like their lowercase forms. (Tasks 3 and 5.)
3. An empty query (`formats ""`) → exit 2 usage error, not "show everything" and not a crash. (Task 5.)
4. Piped output with many targets → every target name appears in full; rich must wrap, never truncate with `…`. (Task 4, `test_table_never_truncates_targets`.)
5. A query that is an existing but empty or unrecognisable file → exit 3 with core's message (`photo.png is empty`). (Task 5.)

---

### Task 1: Format categories

**Files:**
- Modify: `src/backend/core/convertly_core/formats/base.py`
- Modify: `src/backend/core/convertly_core/formats/image.py`, `media.py`, `document.py`, `text.py`
- Modify: `src/backend/core/convertly_core/formats/__init__.py` (export `Category`)
- Modify: `src/backend/core/tests/formats/test_extending.py` (formats defined there now set `category`)
- Test: `src/backend/core/tests/formats/test_formats.py`
- Modify: `docs/howto/extend-core.md` (a new format sets `category`; bump the page's Updated date)

**Interfaces:**
- Produces: `convertly_core.formats.Category` (`StrEnum`: `IMAGE="image"`, `AUDIO="audio"`, `VIDEO="video"`, `DOCUMENT="document"`, `TEXT="text"`); `Format.category: ClassVar[Category]`.

- [ ] **Step 1: Write the failing tests** in `core/tests/formats/test_formats.py`

```python
from convertly_core.formats import FORMATS, Category
from convertly_core.framework.catalog import format_names

def test_every_format_has_a_category():
    assert all(isinstance(cls.category, Category) for cls in FORMATS.values())

@pytest.mark.parametrize(("fmt", "category"), [
    ("png", "image"), ("webp", "image"), ("mp4", "video"), ("mkv", "video"),
    ("mp3", "audio"), ("ogg", "audio"), ("flac", "audio"), ("pdf", "document"),
    ("docx", "document"), ("csv", "text"), ("html", "text"),
])
def test_category_of(fmt, category):
    assert FORMATS[fmt].category == category

def test_no_category_is_a_format_name():
    assert not set(Category) & format_names().keys()
```

And in `test_extending.py`: `test_format_without_category_is_rejected` — defining `class Nocat(Format): extensions = (".nc",)` raises `ValueError` matching `"category"`; existing test formats there get `category = Category.IMAGE` (or fitting).

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest core/tests/formats -n 0`
Expected: FAIL (`ImportError: cannot import name 'Category'`)

- [ ] **Step 3: Implement**

`Category` and `category: ClassVar[Category]` in `base.py`. `Format.__init_subclass__` raises `ValueError(f"Format {cls.__name__} must set category")` for a concrete subclass whose `category` is not a `Category`. Set categories through abstract family bases (`ImageFormat`, `VideoFormat`, `AudioFormat`) or per class; `TextFormat` sets `TEXT`; `ogg` is `AUDIO`. Add one line to `extend-core.md`'s "add a format" section, and one to its converter-options section: option docstrings become the `convertly formats` options table and `--help`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest core/tests -n 0`
Expected: PASS (all core tests, including detection)

- [ ] **Step 5: Commit**

```bash
git add src/backend/core docs/howto/extend-core.md
git commit -m "feat(be): add a category to every format" -m "Refs #40"
```

---

### Task 2: Catalog models, `catalog()` and `converter_options()`

**Files:**
- Modify: `src/backend/core/convertly_core/framework/catalog.py`
- Test: `src/backend/core/tests/framework/test_catalog.py`

**Interfaces:**
- Consumes: `Category`, `Format.category` (Task 1); `registry.classes()`, `registry.describe(name)`, `requirements.check`.
- Produces (all in `convertly_core.framework.catalog`, Pydantic `BaseModel`s with `Field(description=…)` on every field, exactly the fields in spec 5.2):
  - `TargetInfo(format: str, converter: str, available: bool, reason: str | None)`
  - `FormatRow(format: str, category: Category, aliases: list[str], extensions: list[str], mime: str, targets: list[TargetInfo])`
  - `OptionInfo(name, flag, type: Literal["integer","number","boolean","choice","text"], default: JsonValue | None, has_default: bool, minimum: float | None, maximum: float | None, exclusive_minimum: bool, exclusive_maximum: bool, choices: list[str] | None, description: str)`
  - `ConverterInfo(name: str, categories: list[Category], options: list[OptionInfo])`
  - `Catalog(formats: list[FormatRow], converters: list[ConverterInfo])`
  - `type Availability = Callable[[type[Converter]], str | None]`
  - `local_availability(cls: type[Converter]) -> str | None`: first missing requirement's reason, else `None`
  - `catalog(available: Availability = local_availability) -> Catalog`
  - `converter_options(name: str) -> list[OptionInfo]` (raises `UnsupportedConversionError` with suggestions for an unknown name, via `registry.describe`)

- [ ] **Step 1: Write the failing tests** (use `isolated_registry` + `make_converter` from `core/tests/conftest.py`)

```python
@pytest.mark.usefixtures("isolated_registry")
def test_catalog_rows(make_converter):
    registry.register(make_converter("img", {"png", "jpg"}, {"png", "jpg", "gif"}))
    registry.register(make_converter("vid", {"png"}, {"mp4"}, requires=(Module("nope_mod", extra="x"),)))
    cat = catalog.catalog()
    assert [r.format for r in cat.formats] == ["jpg", "png"]          # by category, then name
    png = next(r for r in cat.formats if r.format == "png")
    assert png.category == "image" and png.mime == "image/png" and png.extensions == [".png"]
    assert [t.format for t in png.targets] == ["gif", "jpg", "png", "mp4"]  # same-format kept
    assert png.targets[-1].available is False and "nope_mod" in png.targets[-1].reason
    assert [c.name for c in cat.converters] == ["img", "vid"]
    assert cat.converters[0].categories == ["image"]

@pytest.mark.usefixtures("isolated_registry")
def test_catalog_uses_injected_availability(make_converter):
    registry.register(make_converter("img", {"png"}, {"jpg"}))
    cat = catalog.catalog(lambda cls: "No running worker can do this conversion.")
    assert cat.formats[0].targets[0].available is False

def test_catalog_round_trips_as_json():
    cat = catalog.catalog()
    assert catalog.Catalog.model_validate_json(cat.model_dump_json()) == cat

def test_converter_options_image():
    opts = {o.name: o for o in catalog.converter_options("image")}
    q = opts["quality"]
    assert (q.flag, q.type, q.minimum, q.maximum, q.has_default) == ("--quality", "integer", 1, 100, False)
    s = opts["strip_metadata"]
    assert (s.flag, s.type, s.default, s.has_default) == ("--strip-metadata/--no-strip-metadata", "boolean", True, True)
    assert opts["resize"].type == "text"
    assert s.description.startswith("Remove EXIF")

def test_converter_options_unknown_suggests():
    with pytest.raises(UnsupportedConversionError) as exc:
        catalog.converter_options("imgae")
    assert exc.value.suggestions == ("image",)
```

Plus one `isolated_registry` test with `fields={"mode": (Literal["a","b"], "a"), "ratio": (Annotated[float, Field(gt=0, lt=1)], 0.5)}` asserting `choice` with `choices == ["a","b"]`, and `number` with `exclusive_minimum and exclusive_maximum`.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest core/tests/framework/test_catalog.py -n 0`
Expected: FAIL (`AttributeError: module ... has no attribute 'catalog'`)

- [ ] **Step 3: Implement** in `catalog.py`

Rows: one per canonical source that some registered converter reads; targets sorted available first, then by name (same as `targets_for`). Rows sorted by `(category order in Category, name)`. Converters in registration order. `converter_options` reads `registry.describe(name)["properties"]`, unwraps `anyOf`-with-null the way `cli/convertly_cli/convert/options.py::_resolve` does, and treats `enum` as `choice`, `minimum`/`maximum` as inclusive, `exclusiveMinimum`/`exclusiveMaximum` as exclusive. Keep `Target`, `targets_for`, `sources_for`, `format_names`, `suggest_format` working; rebuilding them on `catalog()` is optional.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest core/tests -n 0 && uv run ty check`
Expected: PASS, no type errors

- [ ] **Step 5: Commit**

```bash
git add src/backend/core
git commit -m "feat(be): add the public catalog shape and converter option info" -m "Refs #40"
```

---

### Task 3: `catalog.resolve(query)`

**Files:**
- Modify: `src/backend/core/convertly_core/framework/catalog.py`
- Test: `src/backend/core/tests/framework/test_catalog.py`

**Interfaces:**
- Produces:

```python
type Via = Literal["format", "category", "converter", "extension", "mime", "none"]

@dataclass(frozen=True, slots=True)
class Match:
    query: str
    via: Via
    formats: tuple[str, ...] = ()
    categories: tuple[Category, ...] = ()
    converters: tuple[str, ...] = ()
    suggestions: tuple[str, ...] = ()

def resolve(text: str) -> Match: ...
```

`via` is `"category"` when a category matched (with or without a converter of the same name), `"converter"` when only a converter did.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize(("text", "via", "formats"), [
    ("jpg", "format", ("jpg",)), (" JPEG ", "format", ("jpg",)), ("tif", "format", ("tiff",)),
    (".jpe", "extension", ("jpg",)), (".PNG", "extension", ("png",)),
    ("image/jpeg", "mime", ("jpg",)), ("AUDIO/MPEG", "mime", ("mp3",)),
])
def test_resolve_formats(text, via, formats):
    m = catalog.resolve(text)
    assert (m.via, m.formats) == (via, formats)

def test_resolve_category_and_converter_together():
    m = catalog.resolve("image")
    assert (m.via, m.categories, m.converters) == ("category", ("image",), ("image",))

def test_resolve_category_only():
    assert catalog.resolve("Video").categories == ("video",)

def test_resolve_typo_suggests():
    m = catalog.resolve("jpgg")
    assert m.via == "none" and m.suggestions[0] == "jpg"

def test_resolve_typo_suggests_categories_and_converters():
    assert "video" in catalog.resolve("vidoe").suggestions

@pytest.mark.parametrize("text", ["", "   ", ".nope", "x/y", "photos/x.png"])
def test_resolve_nothing(text):
    assert catalog.resolve(text).via == "none"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest core/tests/framework/test_catalog.py -k resolve -n 0`
Expected: FAIL (`AttributeError: ... 'resolve'`)

- [ ] **Step 3: Implement `resolve`**

Order from spec 5.3: trimmed, lowercased; format name/alias → category and/or converter (collected together) → `.ext` against `Format.extensions` → text containing `/` against `Format.mime` → none with difflib suggestions over format names, aliases, categories and converter names (cutoff 0.6, canonical, deduplicated, at most 3). Several formats sharing an extension or MIME all match, sorted.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest core/tests -n 0`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/backend/core
git commit -m "feat(be): resolve a formats query to formats, categories or converters" -m "Refs #40"
```

---

### Task 4: `formats` renderer

**Files:**
- Create: `src/backend/cli/convertly_cli/formats/render.py`
- Test: `src/backend/cli/tests/formats/test_render.py`

**Interfaces:**
- Consumes: `Catalog`, `FormatRow`, `ConverterInfo`, `OptionInfo` (Task 2); `Mode` from `convertly_cli.common.output`.
- Produces:
  - `shown_targets(row: FormatRow) -> list[str]` — the targets the table lists: the row's own format removed, unavailable ones suffixed `*`
  - `render_rows(rows: Sequence[FormatRow], mode: Mode) -> RenderableType` — the From / To / Group table
  - `render_options(conv: ConverterInfo, mode: Mode) -> RenderableType` — the per-converter options table
  - `render_missing(cat: Catalog) -> RenderableType` — the "Missing tools" section for `--all`
  - `show(renderables: Sequence[RenderableType], mode: Mode) -> None` — prints to stdout with a `Console` that has `no_color=True, highlight=False` and no markup in PLAIN mode, and `soft_wrap=False` with the terminal width (80 when not a TTY)

- [ ] **Step 1: Write the failing tests** (build `FormatRow`/`ConverterInfo` values by hand; render to text with `rich.console.Console(file=io.StringIO(), width=80, no_color=True).print(...)`)

```python
def row(fmt, targets, category="image"):          # targets: list of (format, available)
    return FormatRow(format=fmt, category=category, aliases=[], extensions=[f".{fmt}"], mime="x/y",
                     targets=[TargetInfo(format=t, converter="c", available=a,
                                         reason=None if a else "Pillow not installed") for t, a in targets])

def test_table_hides_same_format_and_notes_it():
    r = row("jpg", [("png", True), ("jpg", True)])
    assert shown_targets(r) == ["png"]
    assert "re-encode" in text(render_rows([r], Mode.PLAIN))

def test_unavailable_target_is_starred_with_footnote():
    out = text(render_rows([row("png", [("gif", True), ("mp4", False)])], Mode.PLAIN))
    assert "mp4*" in out and "run `convertly formats --all` for install hints" in out

def test_fully_unavailable_row_shows_reason():
    out = text(render_rows([row("mp4", [("webm", False)], "video")], Mode.PLAIN))
    assert "(Pillow not installed)" in out

def test_no_footnote_when_all_available():
    assert "*" not in text(render_rows([row("png", [("gif", True)])], Mode.PLAIN))

def test_table_never_truncates_targets():
    many = [(f"t{i:02d}", True) for i in range(40)]
    out = text(render_rows([row("png", many)], Mode.PLAIN))
    assert all(f"t{i:02d}" in out for i in range(40)) and "…" not in out

def test_options_table_columns():
    image = next(c for c in catalog().converters if c.name == "image")
    out = text(render_options(image, Mode.PLAIN))
    for s in ("Image options", "--quality", "integer", "1–100", "--strip-metadata/--no-strip-metadata", "Remove EXIF"):
        assert s in out

def test_options_table_without_options():
    assert "Plain has no options." in text(render_options(ConverterInfo(name="plain", categories=[], options=[]), Mode.PLAIN))

def test_missing_lists_each_reason_once():
    cat = Catalog(formats=[row("png", [("gif", False)]), row("bmp", [("tiff", False)])], converters=[])
    out = text(render_missing(cat))
    assert out.count("Pillow not installed") == 1 and "Missing tools" in out
```

The exact layout of the same-format note is the builder's (spec allows one category-wide footnote); the test asserts only that it is mentioned and not listed as a target. Bounds render as `1–100` (en dash), open bounds as `>0`, `<1`, one-sided as `≥1`; no default renders `—`; booleans render `on`/`off`.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest cli/tests/formats/test_render.py -n 0`
Expected: FAIL (`ModuleNotFoundError: convertly_cli.formats.render`)

- [ ] **Step 3: Implement `render.py`** with `rich.table.Table` (`box=None`, header underlined by a rule row like the issue's sample); in RICH mode a row whose targets are all unavailable gets `style="dim"`. Columns wrap (`overflow="fold"`), never ellipsis.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest cli/tests/formats -n 0`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/backend/cli
git commit -m "feat(be): render the formats table, options and missing tools" -m "Refs #40"
```

---

### Task 5: `formats` command: query, flags, JSON

**Files:**
- Create: `src/backend/cli/convertly_cli/formats/select.py`
- Modify: `src/backend/cli/convertly_cli/formats/command.py` (rewrite)
- Test: `src/backend/cli/tests/formats/test_formats.py` (rewrite; keep `test_formats_uses_rich_click`)
- Test: `src/backend/cli/tests/convert/test_options.py` (agreement test)
- Modify: `src/backend/AGENTS.md` (CLI module table: `formats/command.py`, `select.py`, `render.py`; "catalog models are the public formats shape"), `README.md` (`convertly formats`, `convertly formats video`)

**Interfaces:**
- Consumes: `catalog()`, `resolve()`, `Match`, models (Tasks 2–3); `render_*`, `show` (Task 4); `Printer`, `Failure`, `Mode`, `choose_mode` (`common/output.py`); `detect_format` (core).
- Produces:

```python
@dataclass(frozen=True, slots=True)
class Selection:
    rows: list[FormatRow]
    converters: list[ConverterInfo]   # whose options tables to show
    lead: list[str]                   # lines before the table ("photo.png: png (image)", ".jpe is jpg (image)")
    trail: list[str]                  # lines after ("These convert to jpg: …", "No conversions from video files yet.")
    match: Match | None

def from_query(cat: Catalog, query: str) -> Selection | Failure     # file check first, then resolve
def from_flags(cat: Catalog, *, source: str | None, target: str | None,
               group: str | None, converter: str | None) -> Selection | Failure
```

Command signature: `formats(query: str | None, *, source, target, group, converter, show_all: bool, json: bool, no_color: bool)` with options `--from`, `--to`, `--group`, `--converter`, `--all`, `--json`, `--no-color`.

- [ ] **Step 1: Write the failing tests** (`run` / `run_main` and `png` fixture from `cli/tests/conftest.py`; fake converters via `make_converter` + the core `isolated_registry` pattern where needed)

```python
def test_bare_formats_table():
    r = run("formats")
    assert r.exit_code == 0 and "From" in r.stdout and "image" in r.stdout
    assert "png -> jpg" not in r.stdout                    # old format gone

def test_query_file(png):
    r = run("formats", png)
    assert r.exit_code == 0 and r.stdout.startswith("photo.png: png (image)")

def test_query_format_lists_sources():
    r = run("formats", "jpeg")
    assert "These convert to jpg:" in r.stdout and "png" in r.stdout

def test_query_category_shows_rows_and_options():
    r = run("formats", "image")
    assert "Image options" in r.stdout and r.stdout.count("Image options") == 1

def test_query_extension_and_mime():
    assert ".jpe is jpg (image)" in run("formats", ".jpe").stdout
    assert run("formats", "image/png").exit_code == 0

def test_query_known_category_without_rows():
    r = run("formats", "video")
    assert (r.exit_code, r.stdout.strip()) == (0, "No conversions from video files yet.")

def test_query_typo():
    r = run_main("formats", "jpgg")
    assert r.exit_code == 2 and "no format, category or converter named 'jpgg'" in r.stderr and "jpg" in r.stderr

def test_query_path_that_does_not_exist_is_no_match(tmp_path):
    r = run_main("formats", tmp_path / "missing.png")
    assert r.exit_code == 2 and "Traceback" not in r.stderr

def test_empty_query_is_usage_error():
    assert run_main("formats", "").exit_code == 2

def test_empty_file_is_input_error(tmp_path):
    (tmp_path / "e.png").write_bytes(b"")
    r = run_main("formats", tmp_path / "e.png")
    assert r.exit_code == 3 and "is empty" in r.stderr

def test_flags_and():
    r = run("formats", "--group", "IMAGE", "--to", "gif")
    assert r.exit_code == 0 and "gif" in r.stdout

def test_flag_from_without_rows():
    assert run("formats", "--from", "pdf").stdout.strip() == "No conversions from pdf yet."

def test_flag_unknown_value():
    r = run_main("formats", "--from", "jpgg", "--json")
    body = json.loads(r.stdout)
    assert r.exit_code == 2 and body["error"]["code"] == "usage" and body["error"]["suggestions"][0] == "jpg"

def test_query_with_filter_flag_conflicts():
    assert run_main("formats", "jpg", "--group", "image").exit_code == 2

def test_json_bare_is_the_catalog():
    body = json.loads(run("formats", "--json").stdout)
    assert body["query"] is None
    assert Catalog.model_validate({k: body[k] for k in ("formats", "converters")}) == catalog()

def test_json_query_keeps_same_format_targets():
    body = json.loads(run("formats", "jpg", "--json").stdout)
    assert body["query"] == {"text": "jpg", "via": "format", "suggestions": []}
    assert "jpg" in [t["format"] for t in body["formats"][0]["targets"]]

def test_all_adds_missing_tools(monkeypatch):
    monkeypatch.setattr(registry.find("png", "jpg"), "requires", (Module("nope_mod", extra="x"),))
    r = run("formats", "--all")
    assert "Missing tools" in r.stdout and "nope_mod not installed" in r.stdout
    assert "*" in run("formats").stdout and "Missing tools" not in run("formats").stdout

def test_plain_output_has_no_escapes():
    assert "\x1b[" not in run("formats", "image").stdout
```

Agreement test in `cli/tests/convert/test_options.py`:

```python
def test_option_info_agrees_with_click_options():
    for cls in registry.classes():
        info = {o.name: o for o in catalog.converter_options(cls.name)}
        for opt in converter_options(cls):
            o = info[opt.name]
            assert o.flag == "/".join([*opt.opts, *opt.secondary_opts])   # "--quality", "--x/--no-x"
            assert (o.type == "boolean") == opt.is_flag
            if isinstance(opt.type, click.IntRange | click.FloatRange):
                assert (o.minimum, o.maximum) == (opt.type.min, opt.type.max)
            if isinstance(opt.type, click.Choice):
                assert o.choices == list(opt.type.choices)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest cli/tests/formats cli/tests/convert/test_options.py -n 0`
Expected: FAIL (old output, missing options)

- [ ] **Step 3: Implement `select.py`**

`from_query`: if `Path(query).is_file()` → `detect_format` (an `InvalidInputError` becomes `Failure("invalid_input", str(err), [], [], None)`) → the source's row, lead `"{name}: {fmt} ({category})"`. Else `resolve`; build the selection per the spec 5.4 table; `via == "none"` (including empty text) → `Failure("usage", f"no format, category or converter named '{query}'.{did_you_mean}", [], list(m.suggestions), None)`. A match with no rows → empty rows and the trail line `No conversions from {category} files yet.` / `No conversions from {fmt} yet.` / `No conversions to {fmt} yet.`.
`from_flags`: normalise each value through `resolve` and require the right kind (format for `--from`/`--to`, category for `--group`, converter for `--converter`); a wrong kind or no match is a `usage` `Failure` with suggestions; filters AND together.

- [ ] **Step 4: Rewrite `command.py`**

Mode from `choose_mode(json=…, quiet=False, no_color=…, isatty=sys.stdout.isatty(), env=os.environ)`; `Printer(mode).fail(...)` for every `Failure`; a query plus any of `--from/--to/--group/--converter` → `Failure("usage", "give QUERY or --from/--to/--group/--converter, not both.", [], [], None)`. JSON: `{"query": None | {"text", "via", "suggestions"}, "formats": [...], "converters": [...]}`, where bare `formats --json` uses every converter. Text: lead lines, `render_rows` (skipped when no rows), trail lines, one `render_options` per selected converter, `render_missing` when `--all`. Empty catalog → `No conversions are registered.`, exit 0. Update AGENTS.md and README.

- [ ] **Step 5: Run the CLI suite and the full check**

Run: `uv run pytest cli -n 0` then, from the repo root, `make check-be` (or `make lint-be typecheck-be test-be`)
Expected: PASS, no ruff or ty errors

- [ ] **Step 6: Commit**

```bash
git add src/backend/cli src/backend/AGENTS.md README.md
git commit -m "feat(be): add the searchable formats table with flags and json" -m "Refs #40"
```

---

## Done when

- `uv run pytest` passes for `core` and `cli`; `make check` is green.
- `convertly formats` fits an 80×24 terminal for the image converter.
- `convertly formats --json` parses as `Catalog` plus `query` and equals `catalog()` with no arguments, ready for PR 3 to serve from the API.
