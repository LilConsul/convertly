# How to extend the core

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-11-30 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

Recipes for growing `convertly_core`. Read [Core architecture](../info/core-architecture.md)
first for how the parts fit together.

**Adding a conversion never needs a change in the CLI or the API.** Formats and converters
register themselves and the CLI turns unknown `--flags` into options. The CLI lists
`registry.supported()`; the API lists what the live workers report in their heartbeats
(`registry.available_names()` on each worker), so a converter whose tools exist only in the
worker image still shows up in `GET /api/v1/formats`.

**Keep the core to what the CLI and API reuse.** Add a setting, option type, requirement kind
or error only when the converter you are writing needs it, not ahead of time.

All paths are relative to `src/backend/core/convertly_core/`.

```mermaid
flowchart TD
    start(["I want to convert X → Y"]) --> q1{"Are X and Y<br/>known formats?"}
    q1 -- no --> R1["1. Add a format"] --> q2
    q1 -- yes --> q2{"Does a converter<br/>already do something similar?"}
    q2 -- no --> R2["2. Add a converter"]
    q2 -- yes --> R2b["Add X / Y to its<br/>sources / targets"]
    R2 --> q3{"Does it need something<br/>the core doesn't have yet?"}
    R2b --> q3
    q3 -- "a new option type" --> R3["3. Options"]
    q3 -- "a library or setting" --> R4["4. Requirements & settings"]
    q3 -- "a new failure kind" --> R5["5. Errors"]
    q3 -- no --> T(["6. Test it"])
    R3 --> T
    R4 --> T
    R5 --> T
```

---

## 1. Add a format

A format is one class. Defining it registers it, makes its name and aliases valid
everywhere, and adds it to detection. Put it in the module for its family:
`formats/image.py`, `audio.py`, `video.py`, `document.py`, `archive.py` or `text.py`. A new family module must be
imported in `formats/__init__.py`.

**Binary format with a signature**

```python
class Avif(ImageFormat):
    extensions = (".avif",)
    mime = "image/avif"
    magic = (b"...",)        # byte prefixes every file of this format starts with
    aliases = ("avifs",)     # optional: other names users may type
```

- `name` defaults to the lowercased class name (`"avif"`).
- `saved_as` is the extension of the files convertly writes, when it is not the name (`alac` is saved as
  `m4a`).
- `label` is its display name in the official spelling, next to `mime` and `extensions`. It
  defaults to `name.upper()` (`"AVIF"`); set it when that is wrong (`label = "WebP"`). It is
  not inherited from a concrete parent format.
- Names and aliases must be unique across all formats, or the class statement raises.
- Subclass the format's family: `ImageFormat`, `AudioFormat`, `VideoFormat`, `DocumentFormat`,
  `ArchiveFormat` or `TextFormat`. The family gives the format its `category`, which `convertly formats` and
  `GET /api/v1/formats` group rows by, and `convertly formats video` searches by. A class that
  subclasses `Format` directly is rejected.
- `compressed = False` if zipping should deflate it (default: stored as-is).

**New category.** A category is a family base, declared once in `formats/base.py`:

```python
class FontFormat(Format, family="font"):
    """Base for font formats."""
```

That registers `font` in `CATEGORIES`: `convertly formats` shows it as a group (families are
listed in the order they are defined), `--group font` and `convertly formats font` find it, and
formats that subclass `FontFormat` belong to it. Nothing else lists the categories. Its label
defaults to `family.capitalize()` (`Font`); pass `label=` next to `family=` to change it:
`class ModelFormat(Format, family="model3d", label="3D model")`.

**Custom check.** Override `sniff(head, path)` when a prefix isn't enough. `head` is the
first 4 KB; `path` lets you look inside containers (see `ZipFormat` in `formats/document.py`).
Lower `priority` (default 10) for a loose check so stricter formats are tried first.

```python
class Webp(ImageFormat):
    extensions = (".webp",)
    mime = "image/webp"

    @override
    @classmethod
    def sniff(cls, head: bytes, path: Path) -> bool:
        return head.startswith(b"RIFF") and head[8:12] == b"WEBP"
```

**Text format.** Chosen by extension, confirmed by `check_text` (gets the decoded file,
raises `ValueError` if invalid):

```python
class Toml(TextFormat):
    extensions = (".toml",)
    mime = "application/toml"

    @override
    @classmethod
    def check_text(cls, text: str) -> None:
        import tomllib
        tomllib.loads(text)
```

The file is decoded by its byte-order mark, as UTF-8 without one. Set `legacy_encodings = True`
for a format whose files are often in an older 8-bit encoding (subtitles in cp1251, ...): text
that is not UTF-8 is then checked as Latin-1, which keeps its ASCII structure, and the
converter decodes it properly once told the encoding.

**Shared base** for a family: `class ZipFormat(Format, abstract=True)` is not registered itself.

---

## 2. Add a converter

A converter is a Pydantic model: its **fields are its options**. It declares `name`,
`sources`, `targets` (and `requires`), and implements `_convert`. Checking requirements,
catching crashes, rejecting empty output, temp dirs, zipping and placing the result are done
for you.

### Step 1 — write `converters/<name>.py`

```python
"""Markdown to HTML with the `markdown` library."""

from pathlib import Path
from typing import override

from convertly_core.framework import Converter, Module, register
from convertly_core.framework.models import ConverterOutput


@register
class MarkdownConverter(Converter):
    """Render Markdown as an HTML fragment."""

    name = "markdown"
    sources = frozenset({"md"})
    targets = frozenset({"html"})
    requires = (Module("markdown", extra="markdown", package="Markdown"),)

    tables: bool = True
    """Render GitHub-style tables."""

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        import markdown  # heavy imports go here, not at the top

        extensions = ["tables"] if self.tables else []
        out = work_dir / f"{src.stem}.html"
        out.write_text(markdown.markdown(src.read_text("utf-8"), extensions=extensions), "utf-8")
        return ConverterOutput(files=[out])
```

### Step 2 — load it

Import the module in `converters/__init__.py`:

```python
from convertly_core.converters import image, markdown  # noqa: F401
```

### Step 3 — add its library as an extra

In `core/pyproject.toml`, and keep `all` listing every extra:

```toml
[project.optional-dependencies]
image = ["pillow>=13.0.0"]
markdown = ["markdown>=3.8"]
all = ["convertly-core[image,markdown]"]
```

Then, from `src/backend`:

```powershell
uv sync --all-extras
```

```powershell
uv run convertly formats markdown
```

### Rules

| Rule | Why |
|---|---|
| `name`, `sources`, `targets`, `requires` are assigned **without** a type annotation | The base declares them as `ClassVar`s; annotating would turn them into options. |
| Formats are canonical names (`"jpg"`, not `"jpeg"`) | `register` rejects aliases and unknown names. |
| No pair is already owned by another converter | `register` rejects overlaps, so lookup is never ambiguous. |
| Every option has a **default** | The CLI and API must work with no options given. |
| Every option has an **attribute docstring** | It is the help text in `--help`, the options table of `convertly formats NAME` and the web form. Leave out bounds, choices and the default: those are shown from the field itself. |
| The **class docstring** is written for users | It heads the converter's panel in `--help` and is the `description` that `GET /api/v1/converters/{name}` returns. Keep notes for developers in comments or the module docstring. |
| Library imports go **inside `_convert`** | Importing the core stays fast; a missing extra disables only this converter. |
| Write output **only into `work_dir`** | The engine moves the result into place and deletes `work_dir`. |
| Take the input format from **`source`**, not from `src` | `source` is the detected canonical format; `src` may have no suffix (a stored upload). |

### Returning and raising

- Return `ConverterOutput(files=[...])`. One file becomes `<stem>.<target>`; several are
  zipped into `<stem>.zip`.
- For expected problems raise a `ConvertlyError` subclass (`InvalidInputError`, `InputTooLargeError`,
  ...): it reaches the caller unchanged, with its code.
- Anything else is wrapped in `ConversionFailedError` for you.

### Options that depend on the target

Mark an option that only works for some targets with `only_for`. The schema then lists its
targets, the wizard skips it for other targets, and a value given for another target is
rejected (`quality only applies to jpg output`). Use the `MISSING` sentinel for "not given":

```python
from pydantic import MISSING, Field

from convertly_core.framework.options import Quality, only_for

    # inside the converter class:
    quality: Quality | MISSING = Field(MISSING, json_schema_extra=only_for("jpg"))
    """JPEG quality. Only for jpg output."""
```

`Converter.applies(name, target)` answers whether an option does anything for a target.
Options are validated with `context={"source": ..., "target": ...}`, so a `field_validator`
can still check rules that depend on the conversion in other ways.

---

## 3. Options

Most options are a plain field: `tables: bool = True`, `quality: Quality = 90`.
Names are snake_case in Python and accepted as `--kebab-case` on the CLI and either spelling
in JSON.

Add to `framework/options.py` only when **two or more converters** need the same thing:

- **A reusable type**, e.g. `Dimensions`. It must accept both the CLI string (`"800x600"`)
  and the typed JSON value (`[800, 600]`), and serialize back to the CLI spelling.
- **An option group** (`OptionGroup` subclass, like `Resizable`) for a set of options that
  converters mix in: `class ImageConverter(Converter, Resizable)`.

**Names.** An option must not use a flag that `convert` defines itself (`--to`, `--output-dir`,
`--json`, `--no-color`, `--help` and the rest; `convertly convert --help` lists them). A CLI test reads
those flags from the `convert` command, so a new one is guarded without a list to update. The check
covers every flag an option defines, including the `--no-x` form of a boolean, so a
`color: bool` field clashes with `no-color` and the CLI tests fail. Each name must also mean the
same kind of option in every converter: a flag in one converter cannot take a value in another,
because the CLI reads `--name` before it knows which converter runs.

**Help.** The attribute docstring of each field is its help text. The options of a converter
are listed in their own panel, titled after the converter's label and the conversion
(`Image options (only for PNG → JPG)`), under the converter's docstring.

**Labels.** An option's display label is its JSON-schema title, generated in sentence case
(`strip_metadata` → `Strip metadata`, `min_ssim` → `Min SSIM`); give `Field(title=...)` to
change it. A choice option (`Literal[...]`) labels each value the same way; name the ones that
read badly with `choice_labels`, merged with `only_for` when the option has both:

```python
from convertly_core.framework.options import choice_labels

    speed: Annotated[
        Literal["fast", "best"],
        Field(json_schema_extra=choice_labels({"fast": "Fast (lower quality)"})),
    ] = "fast"
```

A key that is not one of the values is a typo and fails when the catalog is built. A converter's
label defaults to the sentence case of its `name`; set `label = "..."` when that is wrong.

---

## 4. Requirements and settings

- **Python library**: `requires = (Module("module", extra="name", package="DistName"),)` plus
  the extra in `pyproject.toml` (see step 3 above).
- **An external program**: `requires = (Program("pandoc", install=(("windows", "winget install pandoc"),)),)`.
  It is found through its setting, PATH, or convertly's own copy (`framework/programs.py`), never in the
  current folder; `Program.locate()` gives the path to run. `managed=True` says that `convertly install`
  can download it, as for ffmpeg: the hint then names that command, and the CLI offers the download when
  a conversion needs it. A new managed program also needs its builds in `cli/convertly_cli/install/`.
- **Anything else** (a minimum version, ...): subclass `Requirement` in
  `framework/requirements.py` and implement `missing_reason()`, returning `None` when
  available or a one-line reason that says how to fix it.
- **A setting** (a limit, a program path): add a typed field with a default to
  `CoreSettings` in `core_settings.py`. It is read from `CONVERTLY_<FIELD>`, `.env` or
  `convertly.toml`. Read it through the singleton, `from convertly_core.core_settings import core_settings`;
  in tests, swap it with the `use_core_settings` fixture.
- **Running a program**: call `run_tool([...])` from `convertly_core.framework`, never
  `subprocess` directly. It takes an argument list (no shell), applies
  `tool_timeout_seconds` (or `timeout=`), kills the whole process tree on timeout
  (`ToolTimeoutError`, code `timeout`), and turns a missing program into `MissingToolError`
  and a non-zero exit into `ConversionFailedError`. Each call gets a private `HOME` and
  `TMPDIR` under its working directory, removed afterwards, and on Linux a memory limit
  when `CONVERTLY_TOOL_MEMORY_LIMIT` is set (the worker sets it). The same `prlimit` also caps the
  program's CPU time at the timeout. That limit counts the CPU time of all of its threads together, so
  a tool that keeps N cores busy is stopped after about `timeout / N` seconds of wall time with
  "used more than N s of CPU", not after `timeout`; give a multithreaded tool (ffmpeg, LibreOffice)
  its own `cpu_seconds=`, the timeout times its threads. `on_line=` gets each line of the program's
  stdout while it runs, for progress, and stops the program by raising; `ok_codes=` lists the exit codes
  that are no failure.
- **ffmpeg**: subclass `MediaConverter` (`converters/media/base.py`). `_probe(src)` reads the length and
  the streams, `_encode(src, out, args, info=...)` runs ffmpeg with the demuxer forced, only local files
  allowed, the length and time limits, progress and readable errors. Never call `ffprobe`: the ffmpeg
  that `convertly install` downloads comes without it.
- **Progress**: call `self.report_progress(fraction, stage)` at the steps of `_convert`
  (e.g. `0.1, "decode"`, `0.5, "encode"`). It is a no-op unless the caller asked for progress.
  The engine already reports `start` (0.0) and `done` (1.0); do not throttle, the worker does.

---

## 5. Errors

Prefer the existing errors. Add one only for a failure the user must handle differently:
subclass `ConvertlyError` in `errors.py` with a new stable `code`, export it from
`__init__.py`, and add the code to `EXIT_CODES` in `cli/convertly_cli/common/exit_codes.py` (and to the
API's code → HTTP status mapping, once the API has one). Never rename a code.

---

## 6. Test it

From `src/backend`:

```powershell
uv run pytest
```

```powershell
uv run ruff check . ; uv run ruff format .
```

- `core/tests/framework/test_contract.py` checks **every registered converter** automatically
  (defaults validate, every option has a description, metadata isn't an option, no pair is
  claimed twice).
- Add `core/tests/converters/test_<name>.py`: convert a small sample with `engine.convert`
  and check the output, each option, and each expected error. Skip when the library is
  missing: `pytest.importorskip("markdown")`.
- For a new format, add a detection test (and a near miss that must not match) to
  `core/tests/formats/test_formats.py`.

## Checklist

- [ ] Formats live in their family module.
- [ ] Converter: un-annotated `name`/`sources`/`targets`/`requires`; every option has a default and a docstring.
- [ ] Library imported inside `_convert`; extra added to `pyproject.toml` and to `all`.
- [ ] Converter module imported in `converters/__init__.py`.
- [ ] `uv run convertly formats NAME` shows the options.
- [ ] `docs/formats.md` and the CLI README regenerated (the pre-commit hook or `make formats-docs`).
- [ ] `uv run pytest` and `uv run ruff check .` pass.
- [ ] [Core architecture](../info/core-architecture.md) updated if a module or dependency was added.
