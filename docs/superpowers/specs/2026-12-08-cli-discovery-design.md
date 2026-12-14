# Discovery: `formats` Table with Search, Tab Completion, Worker-Reported Formats (CLI:2)

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-09 | 2026-12-10 | [Denys Shevchenko](https://github.com/LilConsul) |

Issue: [#40](https://github.com/LilConsul/convertly/issues/40), part of epic [#38](https://github.com/LilConsul/convertly/issues/38) (Smart CLI)
Builds on: CLI:1 ([spec](2026-12-06-cli-command-shape-design.md), #70): `catalog`, the
pre-scan in `convert`, generated converter options, output modes, exit codes.
Delivery: three PRs, in this order (section 6).

## 1. Intent

A user should be able to find out what Convertly can do without reading the docs. There are two ways in:

- `convertly formats`: one readable table (each source format and what it can become), plus one
  argument that works out what you meant: a file, a format, an alias, an extension, a MIME type, a
  category, a converter or a typo.
- Tab completion in bash, zsh, fish and PowerShell that only offers valid values, including
  `--to` filtered by the input file and the options of the chosen converter.

The same data feeds the web app. `formats --json` and `GET /api/v1/formats` return one shape,
built by one core function, so the frontend and scripts see what the CLI shows.

That raises a problem that already exists today. The API decides availability by checking converter
requirements **in its own container**, but conversions run on the workers, and the API image is slim
on purpose. With only Pillow nobody notices. Once the ffmpeg and LibreOffice converters from #22
arrive, the API would report them as missing even though every worker has them. So **workers report
what they can run**, and the API trusts that instead of its own machine.

The epic's rule still holds: **no format, category, converter or option list is written into the CLI,
the API or the frontend by hand.** Everything comes from the core registry, the `Format` classes and
the converters' Pydantic fields.

## 2. Goals, non-goals, anti-goals

**Goals**
- `convertly formats` fits on one screen for today's image converter and stays readable with every
  converter from #22.
- One smart argument, plus explicit flags for scripts (`--from`, `--to`, `--group`, `--converter`,
  `--all`, `--json`).
- An options table per converter: option, type, default, allowed values, description.
- `formats --json` and `GET /api/v1/formats` share one stable shape that the frontend uses.
- Completion works in bash, zsh, fish and PowerShell: `convertly completion show|install [SHELL]`.
- The API's view of what is available comes from the live workers, both in `/formats` and when a
  conversion is created.

**Non-goals**
- `info` and `doctor` (#42), which would diagnose tools on the machine. `formats --all` only shows the
  install hint the requirement already gives.
- Batch inputs and globs (#41). Completion of `FILE` stays one path.
- New converters or formats. Only the `category` of the existing formats is added.
- A redesign of the frontend's format list. It switches to the new shape and keeps its look.
- Per-worker or per-queue detail in `/formats` (which worker can do what). Only the union is
  public.

**Anti-goals (a failure even if it technically works)**
- A format, category, converter or option name written by hand anywhere outside its definition.
- Completion that is slow (noticeably over ~300 ms), prints errors into the shell, prompts, or
  starts the wizard.
- `completion install` changing a shell file without saying which file and what it added, or
  adding the line twice when run again.
- The API rejecting conversions while workers restart. A gap in heartbeats must not look like
  "nothing can convert" (section 5.9).
- `formats` in plain or JSON mode relying on colour to carry meaning (dimming alone).

## 3. Constraints

- Everything in CLI:1's section 3: Click plus rich-click, Python 3.14 and the backend style rules, `cli`
  → `core` only, `click.echo`/rich only, `CliRunner` tests, all three OSes.
- Click has completion for bash, zsh and fish only. PowerShell needs our own `ShellComplete` class.
- The API, workers and scheduler of one deployment run the same `convertly_core` version, so a
  converter name means the same pairs on every side.
- `worker/Dockerfile`: the `slow` stage is `FROM fast`, so a slow worker can run everything a fast
  one can. A large input of a fast converter goes to `queue:slow` (`SLOW_QUEUE_MIN_SIZE`).
- Changing `/api/v1/formats` is a breaking change to the API contract: regenerate
  `docs/openapi.json` and `schema.d.ts`, use a `[Shared]` PR with `!`, and fix the frontend in the same PR.
- Redis keys are documented in `docs/info/redis-keys.md` and built with `convertly_core.infra.keys`.

## 4. Approaches considered

**What "Group" means.** The issue's table has a Group column.
- *The converter.* This needs no new concept, but a source like `mp4` goes to `webm` through a video
  converter and to `mp3` through an audio one, so one cell per row cannot name both.
- *A format category (chosen by the user).* Each `Format` declares `category` (image, audio,
  video, document, text). There is one category per row, and `formats video` means video files.

**Where `--json` lives.**
- *CLI only now, API later.* A backend-only PR, but the frontend keeps the old flat pairs.
- *The CLI and the API in #40 (chosen by the user).* `/api/v1/formats` returns the same shape now,
  and the frontend switches to it.

**How the API learns what is available** (chosen by the user: heartbeat field).
- *A `converters` field in each worker's existing `worker:{id}` heartbeat hash (chosen).* A dead
  worker drops out when its key expires, and the API already scans these keys for `/ready`.
- *A separate key per queue (`capabilities:{queue}`).* Faster to read, but it goes stale when a worker
  dies, and keeping it right needs more Lua and scheduler cleanup.
- *Leave the API's local check.* Wrong as soon as #22 lands.

**PowerShell completion** (chosen by the user: our own class).
- *Our own `ShellComplete` subclass, registered with `click.shell_completion.add_completion_class`
  (chosen).* Every dynamic value comes from the same Click code as in the other shells.
- *A third-party package (`click-pwsh` or similar).* Less code, but a small, rarely updated
  dependency.

## 5. Design

### 5.1 Core: format categories

- `convertly_core/formats/base.py` gains
  `class Category(StrEnum): IMAGE, AUDIO, VIDEO, DOCUMENT, TEXT` (values lowercase) and
  `Format.category: ClassVar[Category]`.
- Each format module sets it once through an abstract base (`class ImageFormat(Format,
  abstract=True): category = Category.IMAGE`), or per class where a module mixes categories
  (`media.py`: mp4, webm, mkv are video; mp3, wav, ogg, flac are audio).
  - `ogg` is **audio** (my call): the container can hold video, but people almost always mean
    audio, and #22 is expected to treat it so.
- Registration (`Format.__init_subclass__`) rejects a concrete format without a `category`.
- A category value must not also be a format name or alias. A test checks this over `FORMATS`. A
  category may share a name with a converter (`image` does); section 5.3 shows both.

### 5.2 Core: rows and converter options (`framework/catalog.py`)

These are new Pydantic models. They are the **public JSON shape** that the CLI prints and the API returns,
so they are models rather than dataclasses (the rule for "boundaries"). Each field has a
`Field(description=…)`, which reaches the OpenAPI schema.

```python
class TargetInfo(BaseModel):
    format: str               # canonical target
    converter: str
    available: bool
    reason: str | None        # what is missing; None when available

class FormatRow(BaseModel):
    format: str               # canonical source
    category: Category
    aliases: list[str]
    extensions: list[str]     # with the dot
    mime: str
    targets: list[TargetInfo] # available first, then by name (as targets_for)

class OptionInfo(BaseModel):
    name: str                 # snake_case field name ("min_ssim"); the API's options key
    flag: str                 # "--min-ssim", or "--strip-metadata/--no-strip-metadata"
    type: Literal["integer", "number", "boolean", "choice", "text"]
    default: JsonValue | None # None also when there is no default (MISSING)
    has_default: bool
    minimum: float | None     # inclusive bounds, from ge/le (gt/lt kept as exclusive flags)
    maximum: float | None
    exclusive_minimum: bool
    exclusive_maximum: bool
    choices: list[str] | None
    description: str          # the field's docstring

class ConverterInfo(BaseModel):
    name: str
    categories: list[Category]  # of its sources, sorted
    options: list[OptionInfo]   # in field order

class Catalog(BaseModel):
    formats: list[FormatRow]    # every registered source format, by category then name
    converters: list[ConverterInfo]
```

```python
type Availability = Callable[[type[Converter]], str | None]   # reason, or None if it runs

def local_availability(cls: type[Converter]) -> str | None: ...  # requirement checks here
def catalog(available: Availability = local_availability) -> Catalog: ...
def converter_options(name: str) -> list[OptionInfo]: ...
```

- **Same-format pairs stay in the data** (decided by the user): `targets` of the jpg row includes
  `jpg` when a converter registers jpg→jpg (re-encode with new options, resize). The API, `--json`,
  `--to` completion and `sources_for` all include it. Only the human table hides it (section 5.4).
- Only source formats with at least one registered target get a row. Formats that are only
  targets (if any) appear inside `targets`.
- Availability is **injected**: the CLI uses the local requirement checks, and the API passes one built
  from the live workers (section 5.9). `targets_for`/`sources_for` keep their behaviour; they may be
  rebuilt on top of `catalog()` if that is simpler (builder's call).
- `converter_options` turns a converter's JSON schema (`registry.describe`) into `OptionInfo`.
  `convert/options.py` (Click option generation) **may** move onto `OptionInfo` so that the two can never
  disagree on types and ranges. That is the builder's call, but the CLI's option table and the Click
  options must agree, and a test over every registered converter checks it.

### 5.3 Core: resolving a query (`catalog.resolve`)

```python
@dataclass(frozen=True, slots=True)
class Match:
    query: str
    formats: tuple[str, ...]       # canonical names matched
    categories: tuple[Category, ...]
    converters: tuple[str, ...]
    via: Literal["format", "category", "converter", "extension", "mime", "none"]
    suggestions: tuple[str, ...]   # filled only when via == "none"

def resolve(text: str) -> Match: ...
```

The query is trimmed and lowercased, then tried in this order. The first step that matches wins, except
that category and converter are collected together:
1. **format name or alias** (`jpg`, `jpeg`, `JPEG`), via `normalize_format`;
2. **category and/or converter name** (`video`; `image` matches both);
3. **extension**: starts with `.` (`.m4a`), matched against `Format.extensions`;
4. **MIME type**: contains `/` (`audio/mpeg`), matched against `Format.mime`;
5. **none**: `suggestions` are the closest names over formats, aliases, categories and converters
   (difflib, as `suggest_format`), canonical and deduplicated, best first.

A bare extension without a dot (`jpeg`) is already a name or alias. Several formats sharing an
extension or MIME type all match. Core never touches the file system. Detecting a file's format is
the CLI's step 0 (section 5.4).

### 5.4 CLI: `convertly formats`

```
convertly formats [QUERY] [--from FMT] [--to FMT] [--group CATEGORY] [--converter NAME]
                  [--all] [--json] [--no-color]
```

**The table.** In a terminal (rich mode) it looks like `--help`: one rounded panel per category
(`Image`, `Video`) with `format → targets`, and options panels titled like `convert --help`
(`Image options`, flags, `INTEGER RANGE [1<=x<=100]`, dimmed `[default: …]`), all styled from
rich-click's theme. Plain mode (piped, `NO_COLOR`, `--no-color`) is the borderless table below:

```
 From   To                              Group
 ────   ──────────────────────────────  ─────
 bmp    gif jpg png tiff webp*          image
 jpg    bmp gif png tiff webp*          image
 mp4    gif mkv mov mp3 webm            video   (ffmpeg not found)
 * needs a missing tool; run `convertly formats --all` for install hints
```

- One row per source format, sorted by category, then by name. Targets are space-separated and wrap
  inside their column.
- The table leaves out the row's own format among its targets. When it was there, the row ends with
  `(also re-encodes jpg)`. Every image row has it today, so the builder may move this to one
  footnote ("each image format can also be re-encoded to itself") when every row of a category has it.
- A target whose converter is unavailable here gets a `*`. A row whose **every** target is
  unavailable is dimmed (rich) and ends with its reason in parentheses (all modes), so plain
  mode never depends on colour. The footnote appears only when some `*` is shown.
- The table above is illustrative: today only the image converter exists, its targets are png, jpg,
  gif, bmp, tiff (WebP is a source only), and `heic`, `m4a`, `mov` are not registered formats.
  Availability is decided **per converter class**, so a `*` marks every target of an unavailable
  converter. Tests use fake converters (`isolated_registry`) to cover `*`, dimmed rows and mixed
  rows. Until #22 adds a program requirement, the only missing-tool reasons are Python extras
  ("Pillow not installed (install convertly-core[image])").
- By default every registered row is shown, available or not (my call: the issue's example shows the
  unavailable `mp4` row in the default output). `--all` adds a **Missing tools** section after
  the table: each distinct missing requirement once, with its full install hint and the converters
  that need it.
- No rows at all (nothing registered) is not an error: the command prints "No conversions are registered."
  and exits 0.
- A query or flag that names something real but selects no rows (`formats video`, `--from pdf`
  while no converter reads pdf) is a match, not an error (my call): it prints
  `No conversions from video files yet.` (or `… from pdf …` / `… to pdf …`) and exits 0; `--json`
  gives empty `formats`. Only a name that is nothing at all is exit 2.

**The smart argument.** `QUERY` is handled as follows. The file check comes first, so a file named
`jpg` in the current folder wins, and `formats ./jpg` versus `formats --from jpg` disambiguates:

| QUERY | Output |
|---|---|
| an existing file | `photo.heic: heic (image)`, then its row. An unrecognised format is the usual input error (exit 3) |
| format or alias (`jpg`, `jpeg`) | the jpg row, then `These convert to jpg: bmp gif png tiff` (from `sources_for`) |
| category (`video`) | that category's rows, then an options table for each converter with sources in it |
| converter (`image`) | the rows it serves (only its pairs), then its options table |
| category and converter (`image`) | the category's rows, then the converter's options table (shown once) |
| extension / MIME (`.m4a`, `audio/mpeg`) | the matching row(s), preceded by `.m4a is m4a (audio)` |
| no match (`jpgg`) | `Error: no format, category or converter named 'jpgg'. Did you mean: jpg?` exit 2 |

**Flags** (for scripts; no guessing):
- `--from FMT`: the row of that source. `--to FMT`: the rows that have FMT among their targets.
  `--group CAT`: the rows of that category. `--converter NAME`: its rows and options table. Flags
  combine with AND.
- An unknown value for any flag is a usage error with suggestions (exit 2, the same rendering as CLI:1).
- `QUERY` together with `--from`/`--to`/`--group`/`--converter` is a usage error (my call: two ways
  of asking at once is ambiguous). `--all`, `--json` and `--no-color` combine with anything.

**Options table** (one per converter shown):

```
 Image options
 Option                               Type     Default  Allowed  Description
 --quality                            integer  —        1–100    JPEG quality. Only for jpg output.
 --strip-metadata/--no-strip-metadata flag     on       —        Remove EXIF metadata (camera, GPS). …
 --resize                             text     —        —        …
```

- Built from `converter_options`. The description is the field docstring, wrapping in its column.
  A converter with no options prints `Image has no options.`

**`--json`** prints a `Catalog` (section 5.2), filtered the way the table is, plus the match:

```json
{"query": {"text": "jpg", "via": "format", "suggestions": []},
 "formats": [ …FormatRow… ],
 "converters": [ …ConverterInfo… ]}
```

- `converters` holds the converters whose options the table would show. **Without a query or filter
  it holds every converter**, so `convertly formats --json` is exactly `catalog()` plus
  `"query": null`, which is the same object as `GET /api/v1/formats` apart from that key.
- Errors use the CLI:1 JSON error object (`code` `usage`, `suggestions`) and the same exit status.

**Exit codes**: 0 for anything shown; 2 for no match, a bad flag value or a conflicting argument; 3 for
a file that cannot be read or detected. These are the existing CLI:1 codes; nothing new.

### 5.5 CLI: completion command

```
convertly completion show [SHELL]      # print the script to stdout
convertly completion install [SHELL]   # write it and hook it into the shell
```

- `SHELL` is one of `bash`, `zsh`, `fish`, `powershell` (completed too). When it is left out, the shell
  is detected: on Windows with no `SHELL` variable, `powershell`; otherwise the basename of
  `$SHELL`. An unknown or undetectable shell is a usage error listing the four.
- The script is Click's `source` output for that shell (PowerShell: our class, section 5.6), with
  `prog_name="convertly"` and complete var `_CONVERTLY_COMPLETE`.
- `install` (my calls, so that the shell does not run `convertly` on every start):

  | Shell | Script written to | Hook |
  |---|---|---|
  | bash | `<data dir>/completion.bash` | a `source` line in `~/.bashrc` |
  | zsh | `<data dir>/completion.zsh` | a `source` line in `~/.zshrc` |
  | fish | `~/.config/fish/completions/convertly.fish` | none needed |
  | powershell | `<data dir>/completion.ps1` | a `. '<path>'` line in the current user's all-hosts profile |

  - `<data dir>` is the platform's user data folder for `convertly` (`click.get_app_dir("convertly")`).
  - The PowerShell profile path comes from running `pwsh -NoProfile -Command
    '$PROFILE.CurrentUserAllHosts'`, falling back to `powershell` (5.1) when `pwsh` is missing.
  - The hook line is preceded by a marker comment (`# convertly completion`). Running `install` again
    rewrites the script and leaves the hook alone. It is idempotent.
  - It prints the files it wrote or changed, the exact line it added, and "Restart your shell or
    run: <command>". With `--json`, it prints `{"shell", "script", "hook_file", "hook_added"}`.
  - The file is written UTF-8 with LF line endings (CRLF for the `.ps1`, which PowerShell
    accepts either way; builder's call).

### 5.6 CLI: PowerShell completion class

- `PowerShellComplete(ShellComplete)`, `name = "powershell"`, registered with
  `add_completion_class` at import of the completion module.
- `source_template`: a `Register-ArgumentCompleter -Native -CommandName convertly` script block
  that sets `_CONVERTLY_COMPLETE=powershell_complete` and `COMP_WORDS` (the command line up to the
  cursor; no `COMP_CWORD`: a trailing space means a new, empty word), runs `convertly`, and turns
  each output line into a `CompletionResult`.
- `get_completion_args`: splits `COMP_WORDS` the PowerShell way (quotes group words, a backtick
  escapes, a backslash is literal, so Windows paths survive; Click's POSIX `split_arg_string`
  would eat the backslashes) and drops the program name.
- `format_completion`: one line per item, `type<TAB>value<TAB>help`. For a `file`/`dir` item, the
  script falls back to PowerShell's own path completion for the current word.
- It works on Windows PowerShell 5.1 and PowerShell 7 on every OS.

### 5.7 CLI: dynamic values

> Later: Tab is answered from a cached catalog before the app is imported; see
> [the fast-path spec](2026-12-10-cli-completion-fast-path-design.md). The values below are unchanged.

Everything goes through Click's `shell_complete` on parameters and commands, so all four shells
share it. Completion runs with `resilient_parsing`, which already keeps the wizard away
(`DefaultGroup.parse_args`).

| Where | Offers |
|---|---|
| first argument of `convertly` | subcommand names **and** file paths (a bare FILE runs `convert`) |
| `FILE` of `convert` | file paths (Click's `file` type) |
| `-t/--to` | if FILE is typed and its format is detected: that source's **available** targets (`catalog.targets_for`, `available` only), with the converter name as help; otherwise every format that is some converter's target |
| converter options | once FILE and `--to` are known, the converter's generated options (`--quality`, …) come from the existing pre-scan in `get_params`; Click lists them, completes `Choice` values and shows `--x/--no-x` |
| `formats` QUERY | format names, aliases, categories, converter names |
| `--from` / `--to` of `formats` | format names and aliases |
| `--group` | categories. `--converter`: converter names |
| `completion` SHELL | the four shells |

- Bash uses our own script (`MixedBashComplete`): Click's empties the list when it sees a path item,
  so the first argument could not offer subcommands and files together.
- Completion never raises into the shell. Any error inside a `shell_complete` gives no items
  (logged at DEBUG).
- Speed: detecting the format reads at most 4 KB of the file, and requirement checks are cached and
  cheap (`find_spec`). A test sets a budget for one `--to` completion in-process (builder picks a
  generous CI-safe number).

### 5.8 Worker: report what it can run

- `heartbeat.beat` writes one more field to `worker:{id}`:
  `converters` = a JSON list of the names of registered converters whose requirements pass in this
  process (`registry.classes()` filtered by `catalog.local_availability`), sorted. It is computed
  once at startup and reused for every beat. Requirements do not change while the process runs.
- `docs/info/redis-keys.md`: the `worker:{id}` row gains `converters`, who writes it (the worker
  heartbeat) and who reads it (the API: `/formats`, `POST /conversions`). Update the page's Updated date.

### 5.9 API: availability from live workers

**Repository** (`system/repository.py`; conversions reuses it):
`live_capabilities(redis) -> dict[str, set[str] | None]`: for each queue (`fast`, `slow`), the union of
`converters` over live workers serving it. The value is `None` when **no** live worker serves that queue.
A worker hash **without** a `converters` field (a worker from before this change, during a rolling
deploy) counts as able to run every registered converter (my call: same as today's trust, and it
disappears with the old workers). Redis being unreachable raises, as elsewhere (503).

**The availability rule** (one function in the API, used by both routes):
- A converter can run on a queue when no live worker serves that queue (`None`: the job waits for a
  worker, as it does today) **or** a live worker serving it lists the converter.
- For `/formats`, a converter is available when it can run on its own queue (`cls.queue`). Its reason
  otherwise is `"No running worker can do this conversion."` When no worker serves the queue at
  all, it counts as available and `reason` is `None` (my call: it matches what `POST` accepts; a
  deployment with no workers is reported by `/ready`, not by `/formats`).
- `live_capabilities` is **not** a copy of `live_workers`: that one swallows Redis errors and
  returns 0, this one lets them raise (503).
- Known gap, left for later (my call): `UnsupportedConversionError.possible` (the "did you mean"
  list on a 400 from `POST /conversions`) still comes from `registry.find`'s local check. It only
  feeds suggestions; passing the worker view into `find` is a core API change for its own issue.
- For `POST /conversions`, check the queue the job will actually use (`_queue(checked, size)`, so a
  large input checks `slow`).

**`POST /api/v1/conversions`**: `validate_conversion` gains `check_requirements: bool = True`. The
API passes `False` and applies the rule above instead. A converter that cannot run gets the existing
`501` error for a converter that is not available (`MissingToolError`'s mapping), with the same message as
the reason.

**`GET /api/v1/formats`** returns `FormatsOut`, the core `Catalog` (subclassed as `FormatsOut`
for the `...Out` naming rule; no extra fields), built with the worker-based availability. Public, no
session, as today. It scans the worker keys per request; with a handful of workers that is cheap. No
cache (my call; add one only if it shows up in profiles).

**Contract**: regenerate `docs/openapi.json` and `schema.d.ts`. The PR title is
`feat(shared)!: …` with a `BREAKING CHANGE:` footer naming the new `/formats` shape.

### 5.10 Frontend

- `FormatList` reads `FormatsOut.formats`. It shows each source with its **available** targets only
  (its own format included, as today), and hides rows with none. The look is unchanged (my call; a richer page with categories and options is a
  frontend issue of its own).
- `FormatList.test.tsx` and `App.test.tsx` stubs move to the new shape.

## 6. Delivery

| PR | Contents | Scope |
|---|---|---|
| 1 | 5.1–5.4: `Category`, `catalog()`/`resolve()`/`converter_options()`, the new `formats` command. CLI-only use. | `feat(be)` |
| 2 | 5.5–5.7: `completion show/install`, PowerShell class, dynamic values | `feat(be)` |
| 3 | 5.8–5.10: heartbeat field, API availability and `/formats` shape, frontend, contract regen | `feat(shared)!` |

PR 3 depends on PR 1 (the models). PR 2 depends only on PR 1's `resolve` names for `formats`
completion. PRs 2 and 3 can be built in parallel after PR 1.

## 7. Tests

- **Core**: every `FORMATS` entry has a category, and no category equals a format name or alias.
  `resolve` covers each `via` (with an alias, case, `.ext`, MIME, a category plus converter collision, a
  typo with suggestions). `catalog()` ordering and the injected availability. `converter_options` for
  every registered converter: types, bounds, choices, defaults and `MISSING`.
- **CLI `formats`**: one test per row of the smart-argument table and per flag, with registered
  formats as examples (`photo.png`, `.jpeg`, `image/jpeg`, `jpgg`) or fake converters; the
  issue's `heic`/`m4a`/`mov` examples do not exist yet. Conflicting arguments
  and unknown flag values exit 2. The table hides same-format targets that `--json` keeps. The `*`, the dimmed row's reason and the footnote. `--all` lists each
  missing requirement once. Plain mode has no ANSI codes. `--json` parses as `Catalog` and, without a
  query, equals `catalog()`. The options table agrees with the generated Click options for every converter.
- **CLI completion**: drive Click's completion in-process (`_CONVERTLY_COMPLETE=bash_complete` /
  `powershell_complete` env with `COMP_WORDS`/`COMP_CWORD`, via `CliRunner`). Cover `--to` filtered by a
  real fixture file, converter options after `--to`, the first argument offering both commands and
  files, `formats` values, no output on an internal error, and that the wizard never starts. `install`
  in `tmp_path` with `HOME`/app dir patched: writes the script, adds the hook once, and does
  not duplicate it on a second run. The script each shell gets from `show` is non-empty and names
  `_CONVERTLY_COMPLETE`.
- **Worker**: the heartbeat writes `converters` (a fake converter with a missing requirement is left out).
- **API** (fakeredis): `/formats` with no workers (all available), with a worker lacking a converter
  (unavailable with the reason), and with an old worker without the field. `POST /conversions` gets 501
  when live workers on the job's queue lack the converter, is accepted when no worker serves the queue,
  and a large input is checked against `slow`.
- **Integration** (`integration_tests`): the end-to-end test's heartbeat includes `converters`.
- **Frontend**: `FormatList` renders available targets and hides rows without any.
- Manual, recorded in the PR: tab completion in bash, zsh and PowerShell 7 (Windows), including
  `--to` filtered by the file. This is the issue's acceptance criterion; CI only covers the in-process tests.

## 8. Docs in the same PRs

- `src/backend/AGENTS.md` (PRs 1, 2): CLI module table: `formats/command.py` (table, query, options),
  the new `completion/` folder. The rule "catalog models are the public formats shape".
- `docs/howto/extend-core.md` (PR 1): a new format sets `category`; option docstrings become the
  `formats` options table and `--help`.
- `docs/info/redis-keys.md` (PR 3): `worker:{id}.converters`.
- `README.md` (PRs 1, 2): `convertly formats`, `convertly formats video`,
  `convertly completion install`.

## 9. Left to the builder

- Whether `targets_for`/`sources_for` and `convert/options.py` move onto the new catalog models
  (sections 5.2, 5.7), as long as the agreement test holds.
- Rich table styling, column widths and wrapping, as long as the image rows fit an 80×24 terminal.
- The exact PowerShell script text and the CI time budget for completion.
- The JSON key order and descriptions on the Pydantic fields.
