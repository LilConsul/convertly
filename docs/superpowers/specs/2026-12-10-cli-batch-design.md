# Batch Conversion: Several Inputs, Parallel Runs, a Summary (CLI:3, part 1)

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-13 | 2026-12-13 | [Denys Shevchenko](https://github.com/LilConsul) |

Issue: [#41](https://github.com/LilConsul/convertly/issues/41), part of epic [#38](https://github.com/LilConsul/convertly/issues/38) (Smart CLI)
Builds on: CLI:1 ([spec](2026-12-06-cli-command-shape-design.md)): the pre-scan in `convert`,
generated converter options, output modes, exit codes; CLI:2 ([spec](2026-12-08-cli-discovery-design.md)):
`catalog`, tab completion.
Scope: the first of four parts of #41. This part covers several inputs, globs, `-r`, `--jobs`,
the summary, `--name`, `--skip-existing` / `--update` and `--fail-fast`. The other parts get
their own specs, in this order: (2) presets and pipes, (3) the run log (`retry`, `history`,
`again`), (4) `--replace` and `watch`.

Calls marked **[builder's call, made in design]** were settled by the designer without the
requester; check them when reviewing.

## 1. Intent

Convert many files with one command, and rerun it without redoing work:

```
$ convertly photos/ -r -t webp --quality 80
✓ 47 converted, 2 skipped, 1 failed
  skipped  photos/notes.pdf        pdf → webp is not supported
  skipped  photos/old/a.webp       already webp
  failed   photos/raw/broken.png   cannot read image: truncated file
  --quality not used for: photos/icon.gif (gif → webp has no quality)
```

The epic's rule holds: no format, option or converter list is written into the CLI. Which
file can become what, which option fits which converter, and where each result goes are
all decided by core, from the registry and each converter's fields.

## 2. Goals, non-goals, anti-goals

**Goals**
- `convertly a.png b.jpg "shots/*.png" dir/ -r -t webp`: any number of paths, globs (expanded
  by the CLI, so they work on Windows too) and, with `-r`, folders.
- Mixed batches just work. Each file uses its own converter. Files that cannot become the
  target are skipped and listed in the summary.
- An option typed by mistake is caught before any work starts (requester's decision, see 5.3).
- `--jobs N` parallel conversions; slow converters run one at a time.
- A summary at the end; a non-zero exit code if any file failed.
- `--name "{stem}-small.{ext}"`, `--skip-existing`, `--update`, `--fail-fast`.
- Reruns are cheap: `--skip-existing` on a finished batch converts nothing.
- One input behaves exactly as today: picker, wizard, messages, JSON shape.

**Non-goals (later parts of #41)**
- Presets in `convertly.toml`, `-` for stdin/stdout (part 2).
- `convertly retry`, `history`, `again`, and the run log they need (part 3). This part must
  not block them: per-file results are kept in a model the run log can store later.
- `--replace`, `convertly watch` (part 4).
- API batches (#51). Core's batch planner is written so #51 *can* use it, but this part does
  not change the API.

**Anti-goals (a failure even if it technically works)**
- A typo in an option quietly skipping or ignoring work in every file.
- Numbered outputs piling up on reruns (`a-1.webp`, `a-2.webp`, ...).
- A half-written output after a failure, `--fail-fast` or Ctrl+C.
- Output whose shape depends on how many files a glob happened to match (a script must
  parse the same JSON for one match and for fifty).
- 50 viewer windows opening at once.

## 3. Constraints

- Python 3.14, the backend style in `src/backend/AGENTS.md` (frozen dataclasses for internal
  values, PEP 695, `pathlib`, no `os.path`).
- `core` stays free of terminal code; the CLI stays thin (parse, call core, print).
- Core's `convert()` is the only way to convert. It writes results atomically (`_place`), and
  a result that would overwrite its own input gets the first free `<stem>-N` name
  (`_destination`).
- A converter that yields several files is zipped into `<stem>.zip`; which converters do so
  depends on the input, so the planner cannot know it in advance.
- Converters register on import; a fresh process (Windows `spawn`) must import
  `convertly_core.converters` before it converts anything.
- `CoreSettings` comes from the environment, `.env` and `convertly.toml`; a child process
  rebuilds it the same way.
- Exit codes are documented in `--help` (`common/exit_codes.py`); changing them changes the
  CLI's contract.

## 4. Approaches considered

**A. Planning in core, execution and display in the CLI (chosen by the requester).** A new
`convertly_core.engine.batch` module turns inputs, a target and options into a plan with one
item per file. Each item has its converter, the options that apply to it, its output path
(numbering and `--name` included), or why it is skipped. The CLI expands globs and folders,
runs the plan in parallel and prints progress and the summary. Costs a new core module and a
wider core API. In return, the hard rules are tested once without a terminal, and #51 can
reuse them; the project keeps lookups the API could use in core.

**B. All in the CLI.** `convert/batch.py` plans on top of `registry.find` and
`plan_conversion`. Smaller, but the clash and option-fit rules become CLI-only code #51
would rewrite, and they are harder to test without Click. Not chosen.

**C. A separate `convertly batch` command.** Dropped: the issue wants
`convertly *.png -t webp` to work as is.

**Execution [builder's call, made in design]:** a process pool, not threads. Many converters
do CPU work in Python, where threads would mostly wait on each other. A child that crashes
(a converter that kills its interpreter) stops the pool: the items in flight fail, the rest
end `not_started`, and the batch exits `4` with the "Stopped at" hint (5.7).

## 5. Design

### 5.1 When the batch path is taken

`FILE` becomes `FILE...` (`nargs=-1`, at least one). The batch path is taken when the user
gave more than one argument, any glob, any folder, or `-r`. **[builder's call, made in
design]** This rule looks at what was typed, not at how many files matched, so a script
gets the same output shape whether a glob matched one file or fifty (anti-goal). A single
plain file path takes today's path unchanged.

### 5.2 Expanding inputs (CLI)

- **Globs:** an argument with `*`, `?` or `[` that is not an existing path is expanded by the
  CLI (`Path.glob`, `**` supported), so `convertly "*.png"` and an unquoted `*.png` on Windows
  both work. A glob that matches nothing is a usage error before any work, naming the pattern
  **[builder's call, made in design]**.
- **Folders:** with `-r`, every file under the folder, recursively. Hidden files and folders
  (dot-names) are left out. Without `-r`, a folder is a usage error that says to add `-r`
  **[builder's call, made in design]**: today's message "is a folder, not a file" gains the
  hint.
- **Order and duplicates:** inputs are deduplicated by resolved path and sorted by path. The
  order is stable from run to run, which the numbering (5.4) relies on.
- Files that match but cannot be read are passed through; core reports them per file (5.5).

### 5.3 Options and which file they fit

Decided with the requester: a mixed rule.

- **An option no converter in the batch has** (`--qualty 80`): stop before any work, with
  today's "did you mean" error (`suggest.unknown_option`).
- **An option some converters have and others do not**, or one that does not apply to a
  file's target (`Converter.applies`): it is used where it fits and dropped elsewhere. The
  summary names the files it was not used for, one line per option.
- **An option every converter that has it rejects** (bad value, e.g. `--quality 400`): stop
  before any work with that converter's validation error, as today.

How the pieces split:
- **CLI:** the pre-scan finds the converter for every input (`detect_source` and `-t`), and
  the parse uses the options of all of them (`converter_options` of each). An option name
  shared by two converters with different Click types is parsed per converter
  (`_parsed_options`), so each converter gets a value of its own type. The result handed to
  core is a mapping from converter name to its typed options.
- **Core:** `plan_batch` builds each item's converter with the options that apply to it
  (the same `_build` as `convert`), and records which typed options it dropped for that
  file.

### 5.4 Output names

- **Default:** `<stem>.<target>` next to the input, or in `-o DIR`.
- **Structure under `-o`** (designer's pick, requester did not object): the *contents* of each
  folder argument are merged into `DIR`, keeping their relative paths
  (`photos/ -r -o out`: `photos/old/a.png` → `out/old/a.webp`). For a glob, paths are kept
  relative to its fixed part (`"shots/**/*.png" -o out`: `shots/x/y.png` → `out/x/y.webp`).
  A plain file argument lands directly in `DIR`. Two folders with the same relative path
  (`a/ b/ -r -o out`, both with `x.png`) clash and are numbered like any other clash. So the
  CLI hands core each input with its own relative path, not one `root`.
- **`--name TEMPLATE`:** placeholders `{stem}`, `{ext}` (the target's extension),
  `{source_ext}` and `{n}` (1-based position in the sorted batch). It names a file, not a
  path: a template with a path separator, an unknown placeholder or an empty result is a
  usage error before any work. A template with no dot names no extension, so the
  target's is added (`{n}_{stem}` gives `1_photo.jpg`). Core's `convert()` and `plan_conversion()` gain an optional
  `name: str | None`, so the plan's name is the one written.
- **A single plain file** keeps today's path and JSON, and accepts `--name`, `--skip-existing`
  and `--update` too **[builder's call, made in design]**. A skip prints
  `skipped photo.png: photo.webp exists` (or `is up to date`) and exits `0`; with `--json`
  it prints today's result object plus `"skipped": true` and the `reason`. `--fail-fast` is
  accepted and has no effect.
- **Clashes inside the batch** (requester's decision: number them): when two items would
  write the same path, the first in sorted order keeps the plain name. Later ones get the
  first free `<stem>-N` that is not taken by another item in the batch (`a-1.webp`,
  `a-2.webp`). In a terminal the summary notes `a.jpg → a-1.webp (renamed: a.webp is
  a.png's)`; `--json` always lists `source` and `output`.
- **Inputs are never replaced** (controller's ruling): an output that would land on any input
  of the run (through `--name`, or a skipped input of the target format) is numbered like a
  clash, whatever the flags. A single file whose output would land on itself is numbered the
  same way, even with `--overwrite`.
- **Files already on disk** (requester's decision): they are *not* numbered around. Without a
  flag, an item whose output exists fails with `output_exists` and the batch goes on.
  - `--overwrite` replaces it.
  - `--skip-existing` skips the item when its output exists.
  - `--update` skips it when the output is at least as new as the input (mtime), and replaces
    it otherwise, like `make`.
  These three are mutually exclusive (usage error). The check happens when planning, so a
  rerun with `--skip-existing` starts no worker at all.
- **Several-file results:** an item whose converter yields several files is zipped to
  `<planned stem>.zip` at run time. Clashes between such zips are not numbered in advance; a
  clash at run time fails that item with `output_exists` (left to the builder to improve).

### 5.5 Core API (`convertly_core.engine.batch`)

Sketch, not final names:

```python
type ExistingPolicy = Literal["fail", "overwrite", "skip", "update"]

@dataclass(frozen=True, slots=True)
class Skipped:
    code: str          # "unsupported", "same_format", "exists", "up_to_date", "unknown_format"
    message: str

@dataclass(frozen=True, slots=True)
class BatchItem:
    src: Path
    source_format: str | None
    input_size: int | None           # for the byte-based progress (5.7)
    converter: str | None
    options: dict[str, object]       # the options this item's converter uses
    dropped: tuple[str, ...]          # typed options it does not use
    output: Path | None
    renamed_from: Path | None         # set when numbered to avoid a clash
    outcome: Skipped | Failed | None  # None: to be converted

@dataclass(frozen=True, slots=True)
class BatchPlan:
    target: str
    items: tuple[BatchItem, ...]

@dataclass(frozen=True, slots=True)
class BatchInput:
    src: Path
    relative: Path | None   # where it goes under out_dir (5.4); None: directly in out_dir

def plan_batch(
    inputs: Sequence[BatchInput],
    target: str,
    options: Mapping[str, Mapping[str, object]],   # per converter name
    *,
    out_dir: Path | None = None,
    name: str | None = None,           # the --name template
    existing: ExistingPolicy = "fail",
) -> BatchPlan: ...
```

- It never raises for one bad file; per-file problems are recorded on the item, either as
  *skipped* or as *failed* (see "Skipped or failed" below). It raises a
  `ConvertlyError` only for what spoils the whole batch: an unknown target, an option value
  every converter that has it rejects, a bad template.
- A file whose format equals the target is skipped (`already webp`)
  **[builder's call, made in design]**, rather than copied to `a-1.webp`.
- **Skipped or failed** (one rule for the planner and the runner). *Skipped* means "this file
  is not work to do for this target"; *failed* means "this was work to do, and it went
  wrong". Only failures make the batch fail (5.8) and trigger `--fail-fast`.
  - Skipped: `unsupported` (no converter from its format to the target), `same_format`,
    `exists` (`--skip-existing`), `up_to_date` (`--update`), and `unknown_format` for a file
    whose extension is not one of any registered format (`Thumbs.db`, `.DS_Store`) found by a
    folder or glob **[builder's call, made in design]**.
  - Failed: everything else. That covers an output that exists with no flag (`output_exists`,
    caught at planning), an empty, unreadable or too-large input, a file whose extension names
    a registered format but whose content is not recognized (a corrupt `.png`: the issue's
    acceptance case), a missing tool (`missing_tool`, with the install hint), and every error
    while converting.
  - `Failed` carries the core error's `code`, `message` and details; items failed at
    planning are never started.
- Running one item is `convert(item.src, plan.target, item.options, name=..., overwrite=...)`;
  no second conversion path is added.

### 5.5a Batch events (core, `engine/batch.py`)

A batch reports what happens through events, the way one conversion reports through its
`progress` callback. Core defines them; whoever runs a batch emits them; whoever shows it
listens. The CLI's runner and display are the first pair. They are Pydantic models (not
dataclasses) because they are meant to cross a process boundary today (pool → main process)
and a network boundary later: the planned `batch:{id}:events` SSE stream of the API's batches
(#51) can send the same objects, so the CLI, API and frontend share one vocabulary. Changing
them later is an API change, like the catalog models.

Sketch, not final names; a discriminated union on `type`:

```python
class ItemStarted(BaseModel):
    type: Literal["item_started"]
    index: int                 # the item's position in BatchPlan.items
    src: Path

class ItemProgress(BaseModel):
    type: Literal["item_progress"]
    index: int
    fraction: float            # the item's own Progress, passed through
    stage: str

class ItemFinished(BaseModel):
    type: Literal["item_finished"]
    index: int
    status: Literal["converted", "skipped", "failed", "not_started"]
    output: Path | None
    code: str | None           # skip or error code
    message: str | None
    input_size: int | None
    output_size: int | None
    seconds: float | None

class BatchFinished(BaseModel):
    type: Literal["batch_finished"]
    converted: int
    skipped: int
    failed: int
    not_started: int
    interrupted: bool

type BatchEvent = Annotated[
    ItemStarted | ItemProgress | ItemFinished | BatchFinished, Field(discriminator="type")
]
type BatchListener = Callable[[BatchEvent], None]
```

- Items skipped or failed at planning get an `ItemFinished` right away, before any item
  starts, so a listener sees every item exactly once as finished.
- `BatchFinished` is always the last event, also after `--fail-fast` and Ctrl+C.
- An error raised by a listener is logged and never fails the batch (same rule as
  `progress`, via `guarded`).
- Core also offers the counting that `BatchFinished` needs (a small reducer over events), so
  the CLI's summary and a future API batch record count the same way
  **[builder's call, made in design]**.
- Paths in events are the CLI's local paths; an API version would send its own ids instead.
  That mapping is #51's to design, not this part's.

### 5.6 Running (CLI)

- **`--jobs N`:** default `os.process_cpu_count()`. With `N = 1`, or a single item left after
  planning, items run in this process, with no pool **[builder's call, made in design]**:
  easier to debug, and no process start-up cost.
- **Pool:** `concurrent.futures.ProcessPoolExecutor` with an initializer that imports
  `convertly_core.converters` and configures logging the same way. Each task gets the item
  and an event queue (`multiprocessing.Manager().Queue()`). The child's `progress` callback
  turns each `Progress` into an `ItemProgress` on the queue; the task returns a picklable
  result (the `ConversionResult`, or the `ConvertlyError`'s code, message and details), which
  the main process turns into `ItemFinished`.
- **Runner and display meet only through events:** the runner is
  `run_batch(plan, *, jobs, fail_fast, ..., on_event: BatchListener)` in the CLI, and every
  output mode (rich, plain, JSON, quiet) is a listener. Tests drive the display with a list of
  events and the runner with `list.append`.
- **Slow converters:** items whose converter has `queue = "slow"` are submitted so that at
  most one runs at a time; fast items fill the other slots.
- **`--fail-fast`:** after the first failure no new item starts. Items already running finish
  (their outputs are complete, since `_place` is atomic) **[builder's call, made in design]**.
  Items never started are listed as `not started`.
- **A crashing child** stops the pool the same way: the items in flight fail, the rest end
  `not_started`, and the batch exits `4` with the "Stopped at" hint.
- **Ctrl+C:** the pool is shut down with pending items cancelled. Running children get the
  interrupt too; core never leaves a half-written output. The summary is printed with what
  finished, and the exit status is 130.
- `--keep-times` applies to each output. `--dry-run` prints the plan (5.7) and starts nothing.
- **`--open`** with several inputs is a usage error (anti-goal: 50 windows). **`--reveal`**
  shows the first output in the file manager **[builder's call, made in design]**.
- **No `-t`:** in a terminal, the picker offers every target at least one file can become,
  each with a count ("webp: 47 of 50 files"). Without a terminal, today's `missing_target`
  error **[builder's call, made in design]**.

### 5.7 Output

- **Rich** (sketch approved by the requester), built on Rich, which the CLI already uses for
  its single-file progress (no tqdm). On stderr, through the existing `_Display` delay:

  ```
  ✓ photos/a.png        → a.webp        -38%
  ✓ photos/b.jpg        → b.webp        -52%
  ✗ photos/raw/broken.png   cannot read image: truncated file

  Converting to webp  ━━━━━━━━━━━━━━━━╺━━━━━━━━━━━━  23/50   ✓ 21  ✗ 1  ↷ 1   ~0:14 left
    photos/beach.png     ━━━━━━━━━╺━━━━  62%  encoding
    photos/city.jpg      ━━━━╺━━━━━━━━━  30%  resizing
    photos/raw/big.tif   ━╺━━━━━━━━━━━━   8%  reading
  ```

  - **Lines above the bars** (requester's choice): skipped, failed and renamed files always
    get a line as they finish. Converted files get one only when the batch has at most 200
    items, or with `-v` (constant `LINES_UP_TO`, not a setting); above that the bar and the
    summary say enough.
  - **Overall bar:** fills by bytes (sum of finished input sizes plus each running item's
    fraction of its size, over the batch's total input size), so one big file does not
    throw off the estimate. Next to it: done / total *items*, converted ✓, failed ✗,
    skipped ↷, and the time left once a few items have finished.
  - **One row per running item** (at most `--jobs`): its bar, percentage, the stage name the
    converter reports, and the time it has been running (`0:41`), so a stuck file stands out.
  - **Short paths:** the folder all inputs share is dropped from every line and row, and a name
    too long for its column is cut in the middle (`batch/img_…_036.png`), so the columns
    line up in a narrow terminal. The JSON keeps full paths.
  - **Size change colour:** green when the output is smaller, yellow when it is bigger
    (`+12%`).
  - When the batch ends, the bars go and the summary is printed on stdout.
- **Plain:** one line per finished file as it finishes (`converted a.png → a.webp  -38%`,
  `skipped ...`, `failed ...`), under the same 200-item rule for converted lines, then the
  summary line. Never colour or escapes.
- **Summary line:** `48 converted, 1 skipped, 1 failed in 18.1 s · 142 MB → 61 MB (-57%)`
  (total input size of the converted items and their outputs). Then the skipped and failed
  files with their reasons, the dropped-option lines (5.3) and the renamed files (5.4).
- **Next-step hint** (last line, rich and plain, never in JSON or quiet), so a problem comes
  with its fix:
  - after failures: `1 failed. Fix it, then rerun with --skip-existing to convert only what
    is missing.`
  - after Ctrl+C or `--fail-fast`: `Stopped at 23/50. Rerun with --skip-existing to
    continue.`
  - The rerun suggestion repeats the user's own command with `--skip-existing` added (in
    place of `--overwrite`; a command with `--update` is repeated as it is) when the command
    fits on one line. Part 3's `convertly retry` replaces it later.
- **`--json`:** one object at the end, the same shape for one match or many:
  `{"target": "webp", "items": [{"source", "output", "status", "converter", "code",
  "message", "dropped", "renamed_from", "input_size", "output_size", "seconds"}],
  "summary": {"converted", "skipped", "failed", "not_started"}}`. A single plain file keeps
  today's JSON.
- **Quiet:** nothing on success; the failed and skipped lines on stderr if anything failed.
- **`--dry-run`:** the plan, one line per item (`a.png → a.webp  (image, quality=80)`), or
  the JSON object with `status: "planned"`. It exits with what planning alone decides (5.8):
  `4` if an item already failed, `2` if every item is skipped as unsupported, else `0`.

### 5.8 Exit codes

- No item failed, and at least one converted or skipped as `exists` / `up_to_date`: `0`. A
  rerun with `--skip-existing` that has nothing left to do is a success (the issue's
  "rerunning does no work" case).
- Every item skipped as `unsupported`, `same_format` or `unknown_format`: `2`, since nothing
  the user asked for could happen (requester agreed in conversation).
- Any item failed: a new status **`4`, "some files in a batch failed"** **[builder's call,
  made in design]**. A failed batch then has one status that scripts can test for, whatever
  mix of errors it had. Added to `EXIT_CODES` meanings and to the `--help` table.
- Errors before any work (usage, unknown option, bad template): the statuses they have
  today.
- Interrupted: `130`.

## 6. Delivery

Two PRs, in this order:
1. **Core:** `engine/batch.py` (plan, items, batch events and their counting), the `name`
   parameter on `convert` and `plan_conversion`, and its tests. No CLI change.
2. **CLI:** `FILE...`, expansion, the option parse across converters, the pool, output,
   exit code `4`, completion of further `FILE` arguments (paths), docs.

## 7. Tests

- **Core:** mixed batches (skip reasons), clash numbering (stable order, numbering skips
  names taken in the batch but never names on disk), each `existing` policy, `--update` by
  mtime, `--name` placeholders and its errors, per-converter options and `dropped`, a value
  every converter rejects, missing tools. Tiny generated fixtures, as in the rest of core.
  Batch events: JSON round-trip of each event type, the counting reducer, planning-time
  skips and failures emitted as `ItemFinished` first, a listener that raises is ignored.
- **CLI:** each display mode fed a fixed list of events (no pool), glob expansion (including no match), `-r` with hidden files, folder without `-r`,
  the batch-path rule (one glob match still gives batch JSON), unknown option stops before
  work, `--json` shape, exit codes `0/2/4/130`, `--fail-fast` leaves later items not started,
  `--open` refused, `--jobs 1` in-process, a pool run (one test is enough, marked `slow` if
  it is), the issue's acceptance case: 50 images with one corrupt converts 49, reports the bad
  one and exits non-zero; rerun with `--skip-existing` does no work.

## 8. Docs in the same PRs

- `src/backend/AGENTS.md`: the CLI module table gains the batch modules.
- `docs/info/core-architecture.md`: `engine/batch.py`.
- README CLI section: a batch example and the exit-code table.

## 9. Left to the builder

- Final names of the core types and fields, and of CLI modules (`convert/batch.py`,
  `convert/inputs.py` or similar).
- How the rich display copes with a terminal shorter than `--jobs` running rows.
- Whether several-file zip clashes (5.4) should be numbered at run time.
- How the pre-scan in `ConvertCommand` is generalized to several files without slowing the
  single-file path.
