# Catalog Labels Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-14 | 2026-12-14 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every format, target, category, converter, option and choice in the catalog (`convertly formats --json`, `GET /api/v1/formats`) a human-readable `label`, declared in the backend next to what it describes.

**Architecture:** Labels are class attributes or kwargs on formats, families and converters, and the JSON-schema `title` / a `choice_labels` schema extra on options; each has a default, so new things are labelled automatically. `framework/catalog.py` reads them into the models in `framework/catalog_schemas.py`; the API's `FormatsOut` inherits `Catalog`, so the contract changes with them. The CLI shows category and converter labels in panel titles.

**Tech Stack:** Python 3.14, Pydantic v2, FastAPI, rich/rich-click, pytest, uv; `make api-types` for the contract.

**Spec:** `docs/superpowers/specs/2026-12-14-catalog-labels-design.md`

## Global Constraints

- Keys (`format`, `category`, `name`, choice `value`) are unchanged and stay lowercase snake_case.
- Format labels use the official spelling; the default is `name.upper()`. Overrides: `jpg` → `JPEG`, `webp` → `WebP`, `webm` → `WebM`, `ogg` → `Ogg`, `md` → `Markdown`.
- Categories, converters, options and choices use sentence case with acronyms upper (`Strip metadata`, `Min SSIM`). Acronyms: the existing `_ACRONYMS` set in `framework/options.py` (`ssim`, `dpi`, `fps`, `crf`).
- Category labels are singular: `Image`, `Audio`, `Video`, `Document`, `Text` (default `family.capitalize()`).
- `choices` becomes `list[ChoiceInfo] | null`, `ChoiceInfo = {value: str, label: str}`. Breaking contract change: commit with `!` and a `BREAKING CHANGE:` footer.
- `docs/openapi.json` and `src/frontend/src/lib/api/schema.d.ts` are regenerated (`make api-types`), never hand-edited.
- Work on branch `denys/feat/be/labels`. LF line endings. Commits follow `.gitmessage`, body ends with `Refs #108`. Never `--no-verify`; re-stage after fixing hooks.
- Frontend code is out of scope (follow-up issue).

## Review Focus

1. A format that subclasses another concrete format (e.g. `class Jfif(Jpg)`) must not inherit `JPEG`; it gets its own default. → Task 1 test `test_label_is_not_inherited_from_a_concrete_format`.
2. A `choice_labels({...})` key that is not one of the option's values is a typo that would silently fall back to the default label; it must fail loudly when the catalog is built. → Task 2 test `test_choice_labels_reject_unknown_values`.
3. An option with both `only_for(...)` and `choice_labels(...)` keeps both (targets still limited, labels still used). → Task 2 test `test_choice_labels_combine_with_only_for`.
4. Non-string choice values (`Literal[1, 2]`) produce string `value`s and string labels (`"1"`). → Task 2 test `test_option_choices_carry_labels` (int case).
5. A field with an explicit `Field(title="...")` keeps that title as its label instead of the generated one. → Task 2 test `test_explicit_title_is_the_label`.

---

### Task 1: Format and category labels

**Files:**
- Modify: `src/backend/core/convertly_core/formats/base.py`
- Modify: `src/backend/core/convertly_core/formats/__init__.py` (export `CATEGORY_LABELS`)
- Modify: `src/backend/core/convertly_core/formats/image.py`, `video.py`, `audio.py`, `text.py` (overrides)
- Test: `src/backend/core/tests/formats/test_extending.py`, `src/backend/core/tests/formats/test_formats.py`

**Interfaces:**
- Produces: `Format.label: ClassVar[str]` set on every registered format; `CATEGORY_LABELS: dict[str, str]` (category name → label, same order as `CATEGORIES`), exported from `convertly_core.formats`. Family classes take `label=` in the class statement: `class ImageFormat(Format, family="image", label="Image")` (or omit for the default).

- [ ] **Step 1: Write the failing tests**

In `test_formats.py`:

```python
@pytest.mark.parametrize(
    ("name", "label"),
    [("png", "PNG"), ("jpg", "JPEG"), ("webp", "WebP"), ("webm", "WebM"),
     ("ogg", "Ogg"), ("md", "Markdown"), ("pdf", "PDF")],
)
def test_format_labels(name, label):
    assert FORMATS[name].label == label

def test_category_labels():
    assert CATEGORY_LABELS == {
        "image": "Image", "audio": "Audio", "video": "Video",
        "document": "Document", "text": "Text",
    }
```

(Use the real family order from `CATEGORIES`; assert `list(CATEGORY_LABELS) == list(CATEGORIES)` too.)

In `test_extending.py` (its autouse fixture must also save/restore `CATEGORY_LABELS`):

```python
def test_label_defaults_to_upper_name():
    class Heic(ImageFormat):
        extensions = (".heic",)
    assert Heic.label == "HEIC"

def test_label_override():
    class Avif(ImageFormat):
        label = "AVIF image"
    assert Avif.label == "AVIF image"

def test_label_is_not_inherited_from_a_concrete_format():
    from convertly_core.formats.image import Jpg
    class Jfif(Jpg):
        aliases = ()
    assert Jfif.label == "JFIF"

def test_family_label_default_and_override():
    class FontFormat(Format, family="font"): ...
    class ModelFormat(Format, family="model3d", label="3D model"): ...
    assert CATEGORY_LABELS["font"] == "Font"
    assert CATEGORY_LABELS["model3d"] == "3D model"

def test_label_kwarg_needs_a_family():
    with pytest.raises(TypeError):
        class Bad(ImageFormat, label="Bad"): ...
```

(`Jfif(Jpg)` needs `aliases = ()` and distinct names so registration does not collide; adjust if `extensions` collide — they are not checked.)

- [ ] **Step 2: Run them to see them fail**

Run: `cd src/backend && uv run pytest core/tests/formats -q`
Expected: FAIL (`AttributeError: label`, `ImportError: CATEGORY_LABELS`).

- [ ] **Step 3: Implement**

- `base.py`: add `label: ClassVar[str]` to `Format` (documented in its Attributes). In `__init_subclass__`, take `label: str | None = None`; with `family`, pass it to `_add_family(cls, family, label)`, which stores `CATEGORY_LABELS[family] = label or family.capitalize()`. Without `family` and with `label` → `TypeError`. For a registered format: `cls.label = cls.__dict__.get("label", cls.name.upper())` (`__dict__`, so a concrete parent's label is not inherited).
- Families keep their current statements (defaults give the singular labels); no `label=` needed.
- Overrides: `label = "JPEG"` on `Jpg`, `"WebP"` on `Webp`, `"WebM"` on `Webm`, `"Ogg"` on `Ogg`, `"Markdown"` on `Md`.
- Update the module docstring of `base.py` with one line on labels.

- [ ] **Step 4: Run them to see them pass**

Run: `cd src/backend && uv run pytest core/tests/formats -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/backend/core/convertly_core/formats src/backend/core/tests/formats
git commit -m "feat(be): give formats and categories a display label" -m "Refs #108"
```

---

### Task 2: Option and choice labels

**Files:**
- Modify: `src/backend/core/convertly_core/framework/options.py`
- Modify: `src/backend/core/convertly_core/framework/__init__.py` (export `choice_labels` if `only_for` is exported there; follow its pattern)
- Test: `src/backend/core/tests/framework/test_converter.py`, `src/backend/core/tests/framework/test_options.py`

**Interfaces:**
- Produces:
  - `sentence_case(text: str) -> str` — split on `_`, first word capitalized, the rest lowercase, words in `_ACRONYMS` upper. `"strip_metadata"` → `"Strip metadata"`, `"min_ssim"` → `"Min SSIM"`, `"dpi"` → `"DPI"`, `"crf_value"` → `"CRF value"`, `"1"` → `"1"`.
  - `nice_title(field_name: str, _info: object) -> str` now returns `sentence_case(field_name)`.
  - `CHOICE_LABELS_KEY = "choice_labels"` and `choice_labels(labels: Mapping[str, str]) -> dict[str, JsonValue]` returning `{CHOICE_LABELS_KEY: dict(labels)}`; used as `json_schema_extra=choice_labels({...})`, merged with `only_for` as `json_schema_extra={**only_for("jpg"), **choice_labels({...})}`.

- [ ] **Step 1: Write the failing tests**

In `test_converter.py`, change the existing parametrized `test_nice_title` expectation `("strip_metadata", "Strip Metadata")` to `"Strip metadata"` and add `("crf_value", "CRF value")`. In `test_options.py`:

```python
def test_sentence_case():
    assert sentence_case("high_quality") == "High quality"
    assert sentence_case("1") == "1"

def test_choice_labels_schema_extra():
    assert choice_labels({"fast": "Fast (lower quality)"}) == {
        "choice_labels": {"fast": "Fast (lower quality)"}
    }
```

- [ ] **Step 2: Run to see them fail**

Run: `cd src/backend && uv run pytest core/tests/framework/test_converter.py core/tests/framework/test_options.py -q`
Expected: FAIL (`Strip Metadata` != `Strip metadata`, `ImportError`).

- [ ] **Step 3: Implement** `sentence_case`, the new `nice_title`, `CHOICE_LABELS_KEY` and `choice_labels` in `options.py` as specified above.

- [ ] **Step 4: Run to see them pass**

Run: `cd src/backend && uv run pytest core/tests/framework -q`
Expected: PASS. (The Review Focus tests for choices live in Task 3, where the catalog reads them.)

- [ ] **Step 5: Commit**

```bash
git add src/backend/core/convertly_core/framework src/backend/core/tests/framework
git commit -m "feat(be): sentence-case option titles and add choice labels" -m "Refs #108"
```

---

### Task 3: Labels in the catalog and the API contract

**Files:**
- Modify: `src/backend/core/convertly_core/framework/catalog_schemas.py`
- Modify: `src/backend/core/convertly_core/framework/catalog.py`
- Modify: `src/backend/core/convertly_core/framework/converter.py` (`label` ClassVar)
- Modify: `src/backend/cli/convertly_cli/formats/render.py` (only what the `choices` type change breaks: `_allowed`, `_metavar` use `c.value`)
- Modify: `src/backend/cli/tests/convert/test_options.py:112`, `src/backend/cli/tests/formats/test_render.py` (constructors need `label`)
- Modify: `src/backend/AGENTS.md`, `docs/howto/extend-core.md`
- Regenerate: `docs/openapi.json`, `src/frontend/src/lib/api/schema.d.ts`
- Test: `src/backend/core/tests/framework/test_catalog.py`, `src/backend/api/tests/test_foundation.py`

**Interfaces:**
- Consumes: `Format.label`, `CATEGORY_LABELS` (Task 1); `CHOICE_LABELS_KEY`, `sentence_case` (Task 2).
- Produces (models in `catalog_schemas.py`, each `label: str` with a `Field(description=..., examples=[...])` like its neighbours):
  - `TargetInfo.label` (after `format`), `FormatRow.label` (after `format`).
  - `class CategoryInfo(BaseModel): name: str; label: str`.
  - `Catalog.categories: list[CategoryInfo]` — every category in `CATEGORIES` order, placed before `formats`.
  - `ConverterInfo.label` (after `name`).
  - `class ChoiceInfo(BaseModel): value: str; label: str`.
  - `OptionInfo.label` (after `name`), `OptionInfo.choices: list[ChoiceInfo] | None`.
  - `Converter.label: ClassVar[str] = ""`; the catalog uses `cls.label or sentence_case(cls.name)`. (A default computed at subclass time would be wrong for `make_converter`, which sets `name` after the class is made.)

- [ ] **Step 1: Write the failing tests**

In `test_catalog.py` (alongside the existing tests; use `isolated_registry` + `make_converter` where a throwaway converter is needed):

```python
def test_catalog_labels_formats_targets_categories_converters():
    cat = catalog.catalog()
    jpg = next(r for r in cat.formats if r.format == "jpg")
    assert jpg.label == "JPEG"
    assert {t.format: t.label for t in jpg.targets}["png"] == "PNG"
    assert [c.name for c in cat.categories] == list(CATEGORIES)
    assert cat.categories[0].label == "Image"
    image = next(c for c in cat.converters if c.name == "image")
    assert image.label == "Image"

def test_converter_label_override(make_converter): ...  # cls.label = "Raster image" -> ConverterInfo.label

def test_option_labels():
    opts = {o.name: o for o in catalog.converter_options("image")}
    assert opts["strip_metadata"].label == "Strip metadata"

def test_explicit_title_is_the_label(make_converter):
    # field ("speed", Annotated[int, Field(title="Encoder speed")], 1) -> label "Encoder speed"

def test_option_choices_carry_labels(make_converter):
    # "mode": (Literal["fast", "high_quality"], "fast") ->
    #   [ChoiceInfo(value="fast", label="Fast"), ChoiceInfo(value="high_quality", label="High quality")]
    # "level": (Literal[1, 2], 1) -> [ChoiceInfo(value="1", label="1"), ChoiceInfo(value="2", label="2")]
    # "mode2" with json_schema_extra=choice_labels({"fast": "Quick"}) -> fast's label "Quick", the other default

def test_choice_labels_combine_with_only_for(make_converter):
    # json_schema_extra={**only_for("jpg"), **choice_labels({"a": "A one"})} -> targets == ["jpg"], label "A one"

def test_choice_labels_reject_unknown_values(make_converter):
    # choice_labels({"nope": "X"}) on Literal["a", "b"] -> pytest.raises(ValueError, match="nope")
    # when converter_options(...) is called
```

Update the existing `test_converter_options_choice_and_open_bounds` expectation for `choices` to `[ChoiceInfo(value="a", label="A"), ChoiceInfo(value="b", label="B")]`.

In `api/tests/test_foundation.py`, extend `test_formats_describe_each_source_format` / `test_formats_list_every_converter_with_its_options`:

```python
body = client.get("/api/v1/formats").json()
assert body["categories"][0] == {"name": "image", "label": "Image"}
row = next(r for r in body["formats"] if r["format"] == "jpg")
assert row["label"] == "JPEG" and all("label" in t for t in row["targets"])
assert all("label" in o for c in body["converters"] for o in c["options"])
```

- [ ] **Step 2: Run to see them fail**

Run: `cd src/backend && uv run pytest core/tests/framework/test_catalog.py api/tests/test_foundation.py -q`
Expected: FAIL (no `label`, no `categories`).

- [ ] **Step 3: Implement**

- Models as in Interfaces. Update the module docstring examples where they show `choices`.
- `catalog.py`: fill `label` in `_row` and every `TargetInfo(...)` from `FORMATS[...].label`; build `categories=[CategoryInfo(name=c, label=CATEGORY_LABELS[c]) for c in CATEGORIES]`; `ConverterInfo(label=cls.label or sentence_case(cls.name), ...)`; in `_option`, `label=prop.get("title") or sentence_case(field)`, and choices from `schema["enum"]` as `ChoiceInfo(value=str(v), label=overrides.get(str(v)) or sentence_case(str(v)))` where `overrides = prop.get(CHOICE_LABELS_KEY) or {}`; raise `ValueError(f"choice_labels for {field!r} name unknown values: {sorted(unknown)}")` for override keys not among the values. Read `CHOICE_LABELS_KEY` from `prop` (where `only_for`'s key lives), not from the unwrapped schema.
- CLI `render.py`: `_allowed` joins `c.value`, `_metavar` joins `c.value` (labels are not shown there: the flag takes the value).
- Fix `cli/tests/convert/test_options.py:112` to compare `[c.value for c in o.choices]`; add `label=` to `ConverterInfo`/`OptionInfo` constructors in `cli/tests/formats/test_render.py`.
- `src/backend/AGENTS.md`: add a short `## Labels` section with the keys-vs-labels convention from Global Constraints (keys lowercase, what clients send and type; labels display only; formats official spelling, everything else sentence case with acronyms upper; where each is declared and its default — copy the spec's table). Add to "Adding a converter" step 1: optional `label` when `name.capitalize()` is wrong, `choice_labels` for choice values whose default label reads badly. Mention `label` for formats in `docs/howto/extend-core.md` next to `mime`/`extensions` (that page's header table: bump Updated to 2026-12-14).
- Run `make api-types`.

- [ ] **Step 4: Run to see them pass**

Run: `cd src/backend && uv run pytest -q` then `make check`
Expected: all PASS; `git diff --stat` shows `docs/openapi.json` and `schema.d.ts` changed.

- [ ] **Step 5: Commit**

```bash
git add src/backend docs/openapi.json docs/howto/extend-core.md src/frontend/src/lib/api/schema.d.ts
git commit -m "feat(shared)!: add labels to the format catalog" \
  -m "Formats, targets, categories, converters, options and choices carry a display label, so clients stop keeping their own copies." \
  -m "BREAKING CHANGE: OptionInfo.choices is now a list of {value, label} objects instead of strings." \
  -m "Refs #108"
```

---

### Task 4: CLI shows labels

**Files:**
- Modify: `src/backend/cli/convertly_cli/formats/render.py`
- Modify: `src/backend/cli/convertly_cli/formats/command.py`
- Test: `src/backend/cli/tests/formats/test_render.py`, `src/backend/cli/tests/formats/test_formats.py`

**Interfaces:**
- Consumes: `Catalog.categories`, `ConverterInfo.label` (Task 3).
- Produces: `render_rows(rows: Sequence[FormatRow], mode: Mode, *, categories: Mapping[str, str]) -> RenderableType` (category name → label; RICH panel titles use it, falling back to `category.capitalize()` for a name missing from the map). `render_options` titles use `conv.label`: `f"{conv.label} options"`, `f"{conv.label} has no options."`. `--json` output gains `"categories": [...]` (every `CategoryInfo`, dumped like `converters`).

- [ ] **Step 1: Write the failing tests**

In `test_render.py`:

```python
def test_rich_panels_use_category_labels():
    out = text(render_rows([row("png", [("gif", True)])], Mode.RICH, categories={"image": "Pictures"}))
    assert "Pictures" in out

def test_options_title_uses_converter_label():
    conv = ConverterInfo(name="img", label="Raster image", categories=[], options=[...one option...])
    assert "Raster image options" in text(render_options(conv, Mode.PLAIN))
```

Existing `render_rows(...)` calls pass `categories={}`. PLAIN output still shows the key in the Group column (existing tests keep passing). In `test_formats.py`, assert `convertly formats --json` has `categories` with `{"name": "image", "label": "Image"}`.

- [ ] **Step 2: Run to see them fail**

Run: `cd src/backend && uv run pytest cli/tests/formats -q`
Expected: FAIL.

- [ ] **Step 3: Implement** the signatures above; `command.py` passes `categories={c.name: c.label for c in cat.categories}` to `render_rows` and adds `categories` to `_json`.

- [ ] **Step 4: Run to see them pass**

Run: `cd src/backend && uv run pytest cli/tests -q` then `make check`
Expected: PASS. Spot-check by eye: `uv run convertly formats` and `uv run convertly formats image`.

- [ ] **Step 5: Commit**

```bash
git add src/backend/cli
git commit -m "feat(be): show catalog labels in convertly formats" -m "Refs #108"
```

---

### Task 5: Hand-off

- [ ] **Step 1:** `make check` green on the branch.
- [ ] **Step 2:** Draft the follow-up FE issue text (drop `labelOfFileFormat`/`FileFormat` labels in `src/frontend/src/lib/fileFormats.ts`, use API labels in `FormatList`, `InputFilePanel`, `OutputFormatPicker` and the upload dropzone in `FileUpload.tsx`, which today uppercases extensions). Open it and the PR only with the user's OK.
