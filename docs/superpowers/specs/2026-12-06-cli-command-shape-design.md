# Smart CLI: Command Shape, Output, Smart Errors and Help (CLI:1)

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-07 | 2026-12-07 | [Denys Shevchenko](https://github.com/LilConsul) |

Issue: [#39](https://github.com/LilConsul/convertly/issues/39), part of epic [#38](https://github.com/LilConsul/convertly/issues/38) (Smart CLI)
Base: built on `feat/api-worker-foundation` (core progress hook, `validate_conversion`, the
`engine/` and `framework/` module layout). Rebase again if that branch is rewritten.
Scope: the `convert` command and the group around it. `formats`, tab completion (#40), batch
work (#41), `info`/`doctor` (#42) and desktop integration (#43) are separate designs, but the
pieces built here (catalog, output, prompts) are meant to be reused by them.

## 1. Intent

The CLI should feel smart: a new user can convert a file and fix a mistake without reading
the README. Today it is thin and literal:

```
$ convertly convert photo.jpg -t
Error: Option '-t' requires an argument.
```

After this issue the CLI tells the user exactly what to type next, shows a clear result,
works the same way in scripts (plain text, JSON, stable exit codes), and explains each
converter's options in `--help`.

The epic's rule holds throughout: **no format, option or converter list is hard-coded in
the CLI**. Everything comes from the core registry and each converter's Pydantic fields, so
every converter added by the Convert Targets epic (#22) gets the smart behaviour for free.

## 2. Goals, non-goals, anti-goals

**Goals**
- `convertly photo.png -t webp` works without the word `convert`; `convert` stays as the
  explicit form.
- Converter options are real Click options, generated from the converter's fields once the
  input file and target are known.
- Every user mistake on the way to a conversion gets an answer that says what to type:
  missing file, missing `-t` value, no `-t`, unknown target, unsupported pair, missing tool,
  unknown or invalid converter option.
- A terminal gets colour, a progress bar, an arrow-key picker and a wizard. A script gets
  plain text, `--json`, no prompts and documented exit codes.
- Lookups about formats and converters that the API could also use live in core, not in
  the CLI.

**Non-goals (other issues)**
- `formats` table and search, tab completion (#40). This issue only adds the core lookups
  #40 will build on.
- Several inputs, globs, presets, pipes (#41).
- `info`, `doctor`, install commands per OS (#42).
- `--remote` (dropped from #43 for now).
- Secret options (`--password` for PDFs, #26): generated like any other option for now;
  hidden input is #26's concern.

**Anti-goals (a failure even if it technically works)**
- A format, alias, converter or option name written into CLI code or help text by hand.
- A prompt appearing when stdin or stdout is not a terminal. A script must never hang.
- Colour or escape codes in piped output or with `NO_COLOR` set.
- The CLI re-implementing core validation. Core stays the authority on what is valid; the
  CLI only explains it.

## 3. Constraints

- Click is the base (`click>=8.5.1`); `rich-click` formats help on top of it.
- Python 3.14 and the backend style rules in `src/backend/AGENTS.md` (PEP 695, lazy
  annotations, `match`, frozen slotted dataclasses, mccabe 10, strict `ty`).
- Dependencies point one way: `cli` imports `core`, never the reverse. Core imports no
  terminal library.
- Output goes through `click.echo` or the `rich` console, never `print`.
- Tests use `click.testing.CliRunner`, which is never a TTY.
- Windows, macOS and Linux terminals.

## 4. Approaches considered

**Converter options**

- **A. Passthrough (today).** Unknown `--flags` are collected as strings and validated by
  core. Simple, but "did you mean `--quality`", per-converter help and option completion
  (#40) would each be built by hand from the schema.
- **B. Generated Click options (chosen).** Once the input file and `-t` are known, the
  command adds Click options generated from the converter's fields. Click's own "No such
  option. Did you mean" handling, rich-click's help panels and shell completion then work
  from one source. Harder: the command must find the file and target before Click parses
  the rest of the line.

Picked by the user: B.

**Default command**

- **A group that inserts `convert` (chosen).** If the first token is not a subcommand name
  or a group option, the group parses the line as `convert …`. A real subcommand wins over
  a file with the same name; `./formats` or `convertly convert formats` reaches such a file.
- A single command with subcommands handled as special file names was rejected: help,
  completion and `formats` would all fight over the first argument.

**Where shared logic lives**

- Lookups about formats and converters (what a format can become, "did you mean" over
  format names) go into core, so the API can use them instead of inventing its own.
  Terminal concerns (Click option generation, rendering, prompts, file-name suggestions,
  timing) stay in the CLI. Agreed with the user.

**Arrow-key picker**

- **questionary (chosen):** small, prompt_toolkit-based, works in Windows terminals, has
  `select` with disabled choices and `path` with completion.
- InquirerPy: similar, less maintained. A numbered `rich` prompt: no new dependency, but no
  arrow keys, which the issue asks for.

## 5. Design

### 5.1 Package layout (`src/backend/cli/convertly_cli/`)

| Module | Holds |
|---|---|
| `main.py` | Entry point named in `[project.scripts]`; exports `cli`. Kept so the script entry does not move. |
| `app.py` | `DefaultGroup` (rich-click group that falls back to `convert`), the group, the no-argument wizard hook, `version`, the exit-code epilog. |
| `commands/convert.py` | The `convert` command: its own options, the pre-scan, the callback flow (§5.4). |
| `commands/formats.py` | Today's `formats` command, moved unchanged (its tests too). #40 rewrites it. |
| `options.py` | Converter fields → Click options (§5.5). |
| `suggest.py` | File-name suggestions; turning core error fields into "what to type" lines. |
| `output.py` | Output mode (rich / plain / JSON / quiet), the success line, error rendering, the progress display, sizes and durations. |
| `prompts.py` | `is_interactive()`, the target picker, the wizard. The only module importing questionary. |
| `exit_codes.py` | `EXIT_CODES` (code → exit status and one-line meaning), used by `_fail` and the help epilog. |

`parse_extra` goes away once options are generated.

### 5.2 Core additions (shared with the API)

**`convertly_core/framework/catalog.py`** (new), built on `registry` and `formats`:

```python
@dataclass(frozen=True, slots=True)
class Target:
    format: str            # canonical
    converter: str
    reason: str | None     # None: available; otherwise what is missing and how to fix it

def targets_for(source: str) -> list[Target]: ...   # every registered target, available first
def sources_for(target: str) -> list[Target]: ...   # mirror; Target.format is the source
def format_names() -> dict[str, str]: ...           # every name and alias -> canonical
def suggest_format(text: str, n: int = 3) -> list[str]: ...  # difflib over names and aliases,
                                                    # returns canonical names, deduplicated
```

`resolve(query)` and the grouped `rows()` table belong to #40 and are added there.

**`UnsupportedConversionError`** gains optional, keyword-only structured fields. Message and
`code` are unchanged, so the API's `CORE_STATUS` mapping keeps working:

```python
source: str | None        # canonical, when known
target: str | None        # canonical, when known
possible: tuple[str, ...] # available targets for `source`
suggestions: tuple[str, ...]  # for an unknown format name: suggest_format(...)
```

- `registry.find` fills `source`, `target`, `possible` for an unregistered pair, and
  `suggestions` when a name does not normalize.
- The engine's "Unknown target format" path (`_argument_error`) fills `suggestions`.
- `registry.describe` (unknown converter name) fills `suggestions` over converter names.

**`CheckedConversion`** (from `validate_conversion`) gains `options: dict[str, object]`, the
validated options dumped with defaults, so `--dry-run` can show them and the API can store
exactly what was validated.

**`plan_conversion(src, target, options, *, out_dir=None, overwrite=False)`** (new, in
`engine/conversion.py`, exported from `convertly_core`) returns a `ConversionPlan`:
`source_format`, `target_format`, `converter`, `options` (as in `CheckedConversion`) and
`output` (the path a real run would write). It runs everything `convert` runs before the
converter: preflight (size limit, format detection), converter lookup, requirement check,
option validation and the "output exists" check, raising the same errors. `_execute` and
`plan_conversion` share one private `_output_name(src, target)` helper so the two never
drift. A converter that produces several files is only known after it runs; until a
converter can declare that (PDF → images, #27), the plan names `stem.target`. #27 adds a
`ClassVar` for it and the plan then names `stem.zip`.

Whether the API surfaces the new fields (`more_info`, a better `/formats`) is the API
owner's call; nothing here changes API behaviour.

### 5.3 The group and the default command

- `DefaultGroup.parse_args` looks at the first token. If it is a subcommand name, or one of
  the group's own options (`--help`, `--version`), Click proceeds as usual. Otherwise
  `convert` is inserted in front. This covers `convertly photo.jpg …`,
  `convertly -t png photo.jpg` and `convertly --quality 80 photo.jpg -t jpg`.
- No arguments at all:
  - interactive (§5.8): run the wizard;
  - otherwise: print the group help and exit with status 2 (Click's usage-error status), so
    a script that forgot its arguments fails.
- `convertly --version` prints the version (the `version` subcommand stays).
- Group help lists the commands and ends with the exit-code table (§5.10).

### 5.4 `convert`: flow

Own options (unchanged unless noted):

| Option | Meaning |
|---|---|
| `FILE` | the file to convert (`file: Path` in code; #41 turns it into `FILE...`) |
| `-t/--to FORMAT` | target; **may be given without a value** (see below) |
| `-o/--output-dir DIR` | where to write |
| `--overwrite` | replace an existing output |
| `--dry-run` | validate and show the plan, write nothing |
| `--open` / `--reveal` | open the result / show it in the file manager (`click.launch`, `locate=True` for reveal) |
| `--keep-times` | copy the source's access and modification times to the output (`os.utime`) |
| `-q/--quiet`, `-v/--verbose`, `--json`, `--log-file PATH`, `--no-color` | output (§5.6) |

`-t` with no value: `--to` is declared with `is_flag=False, flag_value=<sentinel>`, so
`convertly photo.jpg -t` reaches our code instead of Click's "requires an argument". It is
then treated exactly like no `-t` at all.

**Pre-scan.** Before Click parses, the command scans the raw arguments for the first
positional token (`FILE`) and the `-t/--to` value (all spellings: `-t png`, `-tpng`,
`--to png`, `--to=png`). If the file exists, its format is detected (`detect_format`) and the
target resolves to a registered pair, the converter class is known and stored in
`ctx.meta`. `get_params(ctx)` then returns the command's own options plus the generated
converter options, so parsing, `--help` and completion all see them, wherever on the line
they appear. If the converter is not known yet, parsing is lenient (unknown options are kept
aside) so the earlier, more useful error is reported first.

**Callback, in order; the first problem wins:**

1. **Input.** Missing file → `InvalidInputError` with up to three similar names from the
   same folder (`difflib.get_close_matches` over the folder's file names), exit 3:
   ```
   Error: photo.jgp not found. Did you mean: photo.jpg?
   ```
2. **Target.**
   - No target, interactive → arrow-key picker over `catalog.targets_for(source)`;
     unavailable targets are shown disabled with their reason. Esc or Ctrl+C aborts (exit
     130).
   - No target, not interactive → error listing what the file can become, exit 2:
     ```
     Error: --to needs a format. photo.jpg (jpg) can become: bmp, gif, png, tiff, webp
     ```
   - Unknown name → `Error: unknown format 'jepg'. Did you mean: jpg?` (exit 2).
   - Known format, unsupported pair → what *is* possible from that source (exit 2).
   - Registered pair whose converter lacks a requirement → name it and how to install it,
     from the requirement's reason (exit 5).
3. **Options.** If the converter only became known in step 2 (picker), the kept-aside
   arguments are parsed now against the generated options. Unknown option → Click's
   "No such option: --qualty. Did you mean --quality?" plus the converter's valid options
   (exit 2). Invalid value (range, type, core validator such as "quality only applies to
   jpg output") → the option name and the message (exit 2).
4. **Run.** `--dry-run` calls `plan_conversion` and prints the converter, the resolved
   options and the output path, then stops. It fails exactly as a real run would, including
   exit 3 when the output exists without `--overwrite`. With `--json` it prints
   `ConversionPlan` as JSON. Otherwise `convert(..., progress=…)` runs with
   only the options the user actually gave (see §5.5), then `--keep-times`, then the result
   line, then `--open`/`--reveal`.

Steps 2 and 3 render from the structured fields on core errors (§5.2) wherever core raises
them, so the CLI does not decide on its own what is supported.

### 5.5 Generated options (`options.py`)

From each converter's JSON schema (`registry.describe`) and fields:

| Field | Click option |
|---|---|
| `int` with `ge`/`le` | `click.IntRange(min, max)` |
| `float` with bounds | `click.FloatRange` |
| `bool` | `--name/--no-name` pair |
| `Literal[...]` / enum | `click.Choice` |
| anything else (e.g. `Dimensions`) | `str`, validated by core |
| default | shown in help; `MISSING` shows nothing |
| docstring | help text |

- Names are kebab-case (`min_ssim` → `--min-ssim`).
- **Only options the user set** (`ctx.get_parameter_source(name)` is `COMMANDLINE`) are
  passed to core, so core defaults and `MISSING` semantics (e.g. `quality` only allowed for
  jpg) stay in core. Values are passed typed (`options_are_strings=False`).
- Generated options appear in help under a panel named after the converter
  ("Image options").
- **Reserved names:** a converter option whose name clashes with a `convert` option
  (`to`, `output-dir`, `json`, …) is a programming error. A test generates the options of
  every registered converter and fails on a clash.
- **One kind per name:** an option name either takes a value in every converter that has
  it, or is a flag (`--x/--no-x`) in every one. The pre-scan relies on this: to find `FILE`
  in `convertly --quality 80 photo.jpg -t jpg` before the converter is known, it asks the
  union of all converters' options whether `--quality` takes a value. A registry-wide test
  enforces the rule, and `docs/howto/extend-core.md` states it for converter authors.

### 5.6 Output (`output.py`)

| Mode | When | Result line | Progress | Errors |
|---|---|---|---|---|
| rich | stdout is a TTY | coloured, `✓ … → …` | stderr, transient | stderr, coloured |
| plain | stdout not a TTY, or `NO_COLOR` / `--no-color` | ASCII, `->`, no colour | none | stderr, plain |
| json | `--json` | one JSON object on stdout | none | JSON on stdout (below) |
| quiet | `-q` | none | none | stderr |

- **Result line:**
  `✓ photo.jpg → photo.png  1.2 MB → 340 KB (-72%)  0.4 s`; plain:
  `photo.jpg -> photo.png  1.2 MB -> 340 KB (-72%)  0.4 s`. Decimal units (kB, MB, GB).
  The CLI measures sizes (`stat`) and time itself; a zipped result adds `, 3 files zipped`.
- **`--json`:** exactly `ConversionResult.model_dump(mode="json")`, so it parses back with
  `ConversionResult.model_validate_json`. On failure:
  `{"error": {"code": …, "message": …, "errors": […], "suggestions": […]}}` on stdout with
  the normal exit status.
  - `code` is the core error's code when core raised it. Errors that start in the CLI use
    two CLI-only codes: `usage` (Click usage errors such as an unknown option, `--to`
    missing in a script, no arguments) and `interrupted` (Ctrl+C). An unexpected exception
    is `error`. Both new codes get entries in `EXIT_CODES` (`usage` → 2,
    `interrupted` → 130).
  - `errors` is core's per-field list (`InvalidOptionsError`), otherwise empty.
  - `suggestions` is a list of strings, each something the user could type in place of the
    wrong token: format names for a target, file paths for a missing file, `--option`
    names for an unknown option.
- **Progress:** a `rich` progress display fed by core's `ProgressCallback`. It starts as a
  spinner with elapsed time and becomes a bar once a fraction strictly between 0 and 1
  arrives, labelled with the stage. It appears only after a short delay (~0.3 s) so fast
  conversions do not flicker.
- **`--verbose`:** after the result, the time spent in each progress stage
  (decode 0.1 s, encode 0.3 s, write 0.0 s), plus debug logging to stderr.
- **`--log-file PATH`:** logging at DEBUG level to that file, configured in the entry point.
- `rich` already honours `NO_COLOR`; `--no-color` sets the same behaviour explicitly.

### 5.7 Smart errors, summary

| Mistake | Message | Exit |
|---|---|---|
| missing file | not found + similar names in that folder | 3 |
| `-t` without a value / no `-t` (script) | what this file can become | 2 |
| no `-t` (terminal) | picker | — |
| unknown target | did you mean (formats and aliases) | 2 |
| unsupported pair | what this source can become | 2 |
| pair lacks a tool | which tool and how to install it | 5 |
| unknown converter option | Click's did-you-mean + valid options | 2 |
| invalid option value | option + message | 2 |
| Ctrl+C | `Interrupted.` | 130 |

### 5.8 Prompts (`prompts.py`)

- `is_interactive()`: stdin **and** stdout are TTYs. Everything interactive goes through
  this one function, so tests can switch it.
- **Target picker:** questionary `select`, available targets first, unavailable ones
  disabled with their reason.
- **Wizard** (`convertly` alone in a terminal):
  1. pick a file (questionary `path`, with completion);
  2. pick a target (the picker above);
  3. "Change options?": if yes, ask each generated option with its default and range;
  4. convert, then print the equivalent command line, so the user learns the short form:
     `Next time: convertly photo.jpg -t png --quality 80`.

### 5.9 Help

- rich-click formatting for every command.
- `convertly convert --help` has an examples epilog. Examples use only commands that work
  with the converters registered at the time; the WebP and PDF examples from the issue
  (`--target-size`, `--password`) are added when #23 and #26 land.
- Context help: `convertly photo.jpg -t png --help` shows the generated options panel
  (type, default, range, description), thanks to the pre-scan.
- The group help ends with the exit-code table (§5.10).

### 5.10 Exit codes

`exit_codes.py` keeps today's mapping (plus `timeout` from the foundation branch) and adds a
one-line meaning per status, rendered in help:

| Status | Meaning |
|---|---|
| 0 | converted |
| 1 | unexpected error |
| 2 | usage: unknown or unsupported format, invalid option |
| 3 | input problem: missing, unreadable, too large, output exists |
| 5 | a required tool is missing |
| 6 | the conversion failed or timed out |
| 130 | interrupted |

The existing test that every core error code has a CLI exit code stays.

### 5.11 Dependencies

- `convertly-cli`: `rich-click`, `questionary` (`uv add --package convertly-cli …`).
- Core: none.

### 5.12 Tests

- `CliRunner` for everything; it is never a TTY, so the default path is the script path.
- Interactive paths: monkeypatch `prompts.is_interactive` and the questionary calls.
- One test per row of §5.7, in both modes where they differ.
- `--json` output validates with `ConversionResult.model_validate_json`; JSON errors parse.
- Plain mode: no ANSI escape codes in output; `NO_COLOR` set with a forced terminal gives no
  colour.
- Default command: `convertly photo.png -t jpg`, options before `FILE`, a file named like a
  subcommand.
- Generated options: every registered converter builds without clashes and its help
  renders; only user-set options reach core (a `MISSING` default is not sent).
- `--dry-run` writes nothing and names the same path a real run produces.
- `--keep-times` copies the modification time.
- Core: `catalog` functions, `suggest_format` over aliases, the new error fields,
  `CheckedConversion.options`.

### 5.13 Docs to update in the same PR

- `src/backend/AGENTS.md`: the CLI layout (§5.1), "terminal code only in `cli`, shared
  lookups in `core.framework.catalog`", `prompts.is_interactive` for tests.
- `docs/howto/extend-core.md`: converter option names must not clash with `convert`'s own
  options; docstrings become CLI help.
- `README.md`: the short form and a few examples.

## 6. Calls made by the designer (check these)

- `convertly` with no arguments outside a terminal exits **2** after printing help (Click's
  usage status), not 0.
- `--json` output is exactly `ConversionResult`; sizes and timing are not added to it, to
  keep "matches `ConversionResult`" literally true.
- In `--json` mode, errors are a JSON object on **stdout** (scripts read one stream).
- Output flags (`--quiet`, `--json`, …) belong to `convert`, not the group, so the
  default-command insertion stays simple. Later commands reuse the same decorator.
- Progress appears after ~0.3 s, on stderr, only in rich mode.
- Missing file is exit 3 (input problem), as today; target and option mistakes are 2.
- Ctrl+C is exit 130 with `Interrupted.`.
- The wizard prints the equivalent command line at the end.
- `--open` and `--reveal` use `click.launch`, with no new dependency.
- Decimal size units (MB, not MiB).
- `--dry-run` goes through a new core `plan_conversion`, which shares the output-name helper
  with the engine and fails like a real run (exit 3 if the output exists).
- One kind per option name across all converters (value or flag), enforced by a test; this
  is what lets converter options come before `FILE`.
- CLI-only JSON error codes `usage` and `interrupted`; `suggestions` are always things the
  user could type.
- Today's `formats` command moves to `commands/formats.py` unchanged until #40.

## 7. Left to the builder

- Exact pre-scan implementation and how lenient parsing keeps unknown arguments aside.
- Colours and the exact rich layout of the result line, progress and errors.
- `difflib` cutoffs and how many suggestions to show (around 3).
- Example lines in the `convert --help` epilog.
- Whether `DefaultGroup` is written by hand or adapted from a small known pattern (no new
  dependency for it).
