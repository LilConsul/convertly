# Right-click conversion and `--notify` Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-15 | 2026-12-17 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Right-click files in Explorer, pick a format, and get the results next to the originals with one notification and no window.

**Architecture:** `convertly integrate install` writes a per-user menu, built from the converter registry, whose entries start `convertlyw TARGET FILE`. Explorer starts one `convertlyw` per file; they hand their files to one process, which runs the normal `convert ... --notify`. A small record of what was written lets later runs keep an installed menu current.

**Tech Stack:** Python 3.14, Click/rich-click, `winreg`, Windows PowerShell 5.1 for toasts, pytest. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-15-cli-right-click-design.md`

## Global Constraints

- Everything in the registry is under `HKCU\Software\Classes`; nothing needs admin rights.
- Menu title "Convert with Convertly"; at most 8 targets, own category first, then by name; "Other..." last; never the file's own format.
- No format, option or converter list in the CLI: formats, labels and targets come from core.
- Gathering: 0.5 s without a new file, 10 s at most; spooled paths older than 60 s are dropped.
- An existing output is never overwritten from the menu. `--json` output and exit codes do not change.
- User text (file names) reaches another program as data, never inside a script's text.
- A failed notification or menu refresh never changes the result of a conversion.
- CI is Linux only: every test runs there unless marked Windows-only. `make check-be` style: ruff, strict ty, pytest, all on the paths below `src/backend`.
- Commits use `feat(be)`, `fix(be)`, `docs(be)`, a body ending `Refs #43`, no attribution lines, never `--no-verify`.
- Registry and Explorer checks run in the user's own terminal: the Claude desktop app writes HKCU and `%APPDATA%` to a private copy.

## Review Focus

1. The cache folder cannot be written, so files cannot be handed over: the process converts its own file alone instead of failing. Test: Task 5.
2. A file is deleted or its drive is unplugged between the click and the run: the notification names the file. Test: Task 6.
3. Two different targets are clicked within half a second: two runs, no file in the wrong one. Test: Task 5.
4. The notification program hangs: it is stopped after 10 s and the conversion still exits with its own status. Test: Task 2.
5. The record file is broken or half written: an ordinary run ignores it, and `install` and `uninstall` still work. Test: Task 4.

## Files

| File (under `src/backend/cli/convertly_cli/`) | Responsibility |
| :-- | :-- |
| `common/notify.py` | Show a `Notice` on this system |
| `convert/notices.py` | What the notice says for a file, a failure or a batch |
| `integrate/menu.py` | The menu as plain data, from core |
| `integrate/windows.py` | The menu as registry values; the registry behind a small protocol |
| `integrate/installed.py` | The record; install, uninstall, refresh, for any system |
| `integrate/command.py` | `convertly integrate install` and `uninstall` |
| `integrate/gather.py` | Handing files over to one process; standard library only |
| `integrate/windowless.py` | `convertlyw` |
| `integrate/console.py` | The window behind "Other..." |

---

### Task 1: Check the menu on real Explorer (throwaway)

**Files:** a PowerShell script in the scratchpad; nothing is committed.

- [ ] **Step 1: Write the script.** It registers `SystemFileAssociations\.jpg\shell\ConvertlySpike` with `MUIVerb`, `MultiSelectModel=Player` and `ExtendedSubCommandsKey\Shell\01png` (`MUIVerb=PNG`, `MultiSelectModel=Player`), whose `command` appends `"%1"` as a line to a log file. A `-Remove` switch deletes the key.
- [ ] **Step 2: The user runs it** in their own terminal and picks the entry for 1, 16 and 100 JPEGs. Expected: the submenu opens, and the log gains 1, 16 and 100 lines.
- [x] **Step 3: Record the result** here. Windows 11: the documented `ExtendedSubCommandsKey` subkey shows the entry but a click fails with "no app associated". An empty `SubCommands` value with a nested `shell` key works, and so does `ExtendedSubCommandsKey` as a value. With `MultiSelectModel=Player` on the entry and its targets, 16 files started 16 processes, without a console through `pythonw`; 100 files are checked in Task 7. Task 3 uses the `SubCommands` form. Original instruction: if `Player` fails, set `MULTI_SELECT = "Document"` in Task 3 and correct the limit to 15 in the spec and docs. If it runs once with only the first file, stop and go back to the design.
- [x] **Step 4: Run it with `-Remove`.**

### Task 2: `--notify`

**Files:**
- Create: `common/notify.py`, `convert/notices.py`
- Modify: `common/output.py` (`Printer`), `convert/command.py`, `convert/batch.py`, `docs/cli/convert.md`
- Test: `src/backend/cli/tests/common/test_notify.py`, `src/backend/cli/tests/convert/test_notices.py`

**Interfaces (produces):**
- `notify.Notice(title: str, body: str, error: bool = False)`, frozen dataclass.
- `notify.command_for(notice: Notice, platform: str, app_id: str) -> tuple[list[str], dict[str, str]]`: the program to start and the variables to add to its environment.
- `notify.show(notice: Notice) -> bool`: runs it, True if it worked. Never raises.
- `notify.NO_WINDOW_VAR = "CONVERTLY_NO_WINDOW"`: set by `convertlyw`; then an `error` notice that cannot be shown becomes a message box (`ctypes.windll.user32.MessageBoxW`).
- `notify.APP_ID = "Convertly"`.
- `Printer(mode, on_failure: Callable[[Failure], None] | None = None)`: `fail` calls it before exiting.
- `notices.converted(output: Path, target: str) -> Notice`, `notices.failed(name: str, message: str) -> Notice`, `notices.skipped(name: str, reason: str) -> Notice`, `notices.batch(finished: Sequence[ItemFinished], plan: BatchPlan) -> Notice`.

- [ ] **Step 1: Write the failing tests for the wording** in `test_notices.py`:

```python
assert notices.converted(Path("a/photo.png"), "png") == Notice("Converted to PNG", "photo.png")
assert notices.failed("photo.jpg", "bad data") == Notice("Could not convert photo.jpg", "bad data", error=True)
assert notices.skipped("photo.jpg", "photo.png exists") == Notice("Nothing converted", "photo.jpg: photo.png exists")
# batches, built with plan_batch on real files in Downloads/ and hand-made ItemFinished events
#  10 converted                 -> "10 files converted to PNG", "Downloads"
#  1 converted, 2 skipped       -> "1 file converted to PNG", "Downloads, 2 skipped"
#  from two folders             -> body "in several folders"
#  8 converted, 2 failed        -> "8 of 10 files converted to PNG", "a.jpg: bad data, and 1 more", error=True
#  10 failed                    -> "Could not convert 10 files", "a.jpg: bad data, and 9 more", error=True
#  all skipped                  -> "Nothing converted", "a.jpg: already png"
```

- [ ] **Step 2: Write the failing tests for delivery** in `test_notify.py`, with the name `it's "$(x)" & <b> żółć.png`:

```python
argv, env = command_for(Notice("T", NAME), "win32", "Convertly")
assert NAME not in " ".join(argv)
assert env == {"CONVERTLY_TITLE": "T", "CONVERTLY_BODY": NAME, "CONVERTLY_APP_ID": "Convertly"}
argv, _ = command_for(Notice("T", NAME), "darwin", "")
assert argv[0] == "osascript" and argv[-2:] == ["T", NAME]
argv, _ = command_for(Notice("T", NAME), "linux", "")
assert argv == ["notify-send", "--app-name=Convertly", "--", "T", html.escape(NAME, quote=False)]
```

Also: `show` returns False and logs a warning when the program is missing, exits non-zero, or runs past 10 s (monkeypatch `subprocess.run`, check `timeout=10`); with `NO_WINDOW_VAR` set, an error notice calls the message box and a success notice does not.

- [ ] **Step 3: Write the failing tests for the flag** in `test_notices.py`, with `notify.show` replaced by a list's `append`: one file, a batch, a missing file and `--skip-existing` each give exactly one notice; `--dry-run`, Ctrl+C and no `--notify` give none; `--json --notify` prints the same JSON as `--json`; a `show` that returns False leaves exit code 0.
- [ ] **Step 4: Run them.** `uv run pytest cli/tests/common/test_notify.py cli/tests/convert/test_notices.py -n 0`. Expected: FAIL, modules not found.
- [ ] **Step 5: Implement `notify.py`.** On Windows run `%SYSTEMROOT%\System32\WindowsPowerShell\v1.0\powershell.exe -NoProfile -NonInteractive -Command SCRIPT` with `CREATE_NO_WINDOW` (PowerShell 7 cannot load these types). `app_id` is `APP_ID` if `HKCU\Software\Classes\AppUserModelId\Convertly` exists, else PowerShell's own, `{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe`. SCRIPT:

```powershell
$ErrorActionPreference = 'Stop'
$manager = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$xml = $manager::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$text = $xml.GetElementsByTagName('text')
[void]$text.Item(0).AppendChild($xml.CreateTextNode($env:CONVERTLY_TITLE))
[void]$text.Item(1).AppendChild($xml.CreateTextNode($env:CONVERTLY_BODY))
$manager::CreateToastNotifier($env:CONVERTLY_APP_ID).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
```

  On macOS: `osascript -e 'on run argv' -e 'display notification (item 2 of argv) with title (item 1 of argv)' -e 'end run' TITLE BODY`.
- [ ] **Step 6: Implement `notices.py` and the flag.** `--notify`, help "Show a desktop notification when done.", placed after `--reveal`. `BatchRequest` gains `notify: bool`; `_FirstOutput` in `batch.py` also keeps the finished items. The label is `FORMATS[target].label`.
- [ ] **Step 7: Run the tests, then the whole CLI suite.** `uv run pytest cli`. Expected: PASS.
- [ ] **Step 8: Document the flag** in `docs/cli/convert.md` (the flag table copies `--help`) and commit: `feat(be): notify when a conversion ends`.

### Task 3: The menu and the registry

**Files:**
- Create: `integrate/__init__.py` (docstring only), `integrate/menu.py`, `integrate/windows.py`
- Test: `src/backend/cli/tests/integrate/__init__.py`, `test_menu.py`, `test_windows.py`

**Interfaces (produces):**
- `menu.Entry(target: str, label: str)`; `type menu.Menu = dict[str, tuple[Entry, ...]]`, keyed by extension with its dot; `menu.build_menu() -> Menu`; `menu.MAX_TARGETS = 8`.
- `type windows.Values = dict[str, dict[str, str]]`: registry key below `Software\Classes` -> value name -> text (`""` is the default value).
- `windows.Registry` protocol: `exists(key) -> bool`, `subkeys(key) -> list[str]`, `has_values(key) -> bool`, `set_value(key, name, text)`, `delete(key)` (a key without subkeys), `changed()` (tells Explorer: `SHChangeNotify(SHCNE_ASSOCCHANGED)`).
- `windows.WinRegistry(root: str = r"Software\Classes")`, Windows only.
- `windows.WindowsMenu(registry: Registry, command: Path)` with `entries() -> Values`, `write(values: Values) -> None`, `remove() -> list[str]` (the keys removed), `present() -> bool`.

- [ ] **Step 1: Write the failing menu tests.** With the real registry: `[e.target for e in build_menu()[".jpg"]] == ["bmp", "gif", "png", "tiff", "webp"]`, `.jpeg` equals `.jpg`, and webp's label is "WebP". With `isolated_registry` and a fake converter from png to 10 targets: 8 entries, png's own category first, then by name. A converter with a missing requirement adds no entry, and a format without targets has no key.
- [ ] **Step 2: Write the failing registry tests** against a `MemoryRegistry` in `cli/tests/integrate/conftest.py`:

```python
BASE = r"SystemFileAssociations\.jpg\shell\Convertly"
values = WindowsMenu(registry, Path(r"C:\x y\convertlyw.exe")).entries()
assert values[BASE] == {
    "MUIVerb": "Convert with Convertly", "MultiSelectModel": "Player", "SubCommands": ""
}
shell = BASE + r"\shell"
assert values[shell + r"\03png"] == {"MUIVerb": "PNG", "MultiSelectModel": "Player"}
assert values[shell + r"\03png\command"] == {"": r'"C:\x y\convertlyw.exe" png "%1"'}
assert values[shell + r"\99other\command"] == {"": r'"C:\x y\convertlyw.exe" --pick "%1"'}
assert values[r"AppUserModelId\Convertly"] == {"DisplayName": "Convertly"}
```

  And: writing twice leaves the same state; writing a smaller menu deletes the stale keys; `write` sets new values before it deletes any (a registry that fails on the first `delete` still has the new menu, and `present()` is True); `remove` restores the exact starting state, keeps another program's `shell\Other` key and a `.jpg` key with a value, finds a `.old` extension that no format has, and never deletes the root.
- [ ] **Step 3: Write the Windows-only test** (`skipif(sys.platform != "win32")`): the write, rewrite and remove cases on `WinRegistry(rf"Software\ConvertlyTest-{uuid4()}")`, with the test root deleted afterwards.
- [ ] **Step 4: Run them.** `uv run pytest cli/tests/integrate -n 0`. Expected: FAIL.
- [ ] **Step 5: Implement** both modules. Sub-entries are named with a two-digit position, because Explorer sorts them by key name. Import `winreg` only inside `if sys.platform == "win32":`.
- [ ] **Step 6: Run the tests and `uv run ty check`.** Expected: PASS. Commit: `feat(be): describe the right-click menu in the registry`.

### Task 4: `integrate install`, `uninstall` and the refresh

**Files:**
- Create: `integrate/installed.py`, `integrate/command.py`, `docs/cli/integrate.md`
- Modify: `app.py`, `Makefile`, `docs/cli/README.md`, `src/backend/AGENTS.md`, `src/backend/cli/tests/conftest.py`
- Test: `src/backend/cli/tests/integrate/test_installed.py`, `test_command.py`

**Interfaces:**
- Consumes: `WindowsMenu`, `Values` (Task 3).
- Produces:
  - `installed.Integration` protocol: `entries`, `write`, `remove`, `present`, as `WindowsMenu` has them.
  - `installed.current() -> Integration | None`: None where unsupported. Its command is `convertlyw.exe` in `sysconfig.get_path("scripts")`.
  - `installed.record_path() -> Path`: `right-click.json` in `completion.install.data_dir()`.
  - `installed.install(integration) -> None`, `installed.uninstall(integration) -> list[str]`, `installed.refresh(integration: Callable[[], Integration | None] = current) -> bool`.
  - `app.after_run() -> None`: closes logging, refreshes Tab's catalog, then the menu. `app.main` calls it in its `finally`.

- [ ] **Step 1: Isolate the tests first.** An autouse fixture in `cli/tests/conftest.py` points `record_path` into `tmp_path`, so no test can touch a developer's real menu.
- [ ] **Step 2: Write the failing tests for the record**, with a fake `Integration`. The record is `{"schema": 1, "environment": sys.prefix, "entries": {...}}`. `refresh` writes when a label or target changed, and does nothing (returns False, no write) when: nothing changed; there is no record; the record is broken JSON or another schema; `environment` differs; `present()` is False; it runs after `uninstall`. When `write` raises `OSError`, it returns False, logs at debug level and leaves the record as it was, and the next call writes. `uninstall` works with a missing or broken record, and deletes it.
- [ ] **Step 3: Write the failing command tests.** `install` prints `Added "Convert with Convertly" for 9 file types.` (the count comes from the menu), and on the next line where Windows 11 shows it. `uninstall` prints `Removed "Convert with Convertly".`, or `Nothing to remove.` with exit 0. `--json` prints `{"extensions": [...], "command": "..."}` and `{"removed": [...]}`. Where `current()` is None both exit 2 with "right-click integration supports only Windows for now". A missing `convertlyw.exe` fails with the hint to rerun `make install-cli`. In `run_main`, a refresh that raises leaves output and exit code of `formats` unchanged, and `version` never calls it.
- [ ] **Step 4: Run them.** Expected: FAIL.
- [ ] **Step 5: Implement.** `refresh` reads the record before it imports anything else of `integrate`, and runs only when the converters were loaded, like the catalog. `uninstall` also deletes the `clicks` folder and `right-click.log` from `completion.cache.cache_dir()` (Tasks 5 and 6 write them).
- [ ] **Step 6: Makefile.** `uninstall-cli` runs `-convertly integrate uninstall` first, inside `ifeq ($(OS),Windows_NT)`; its help line names the menu.
- [ ] **Step 7: Docs.** `docs/cli/integrate.md` (Status `Current`): install, where Windows 10 and 11 show it, what a click does, existing outputs, 100 files, that it stays current by itself, uninstall, and how to bring back the classic menu for oneself (`HKCU\Software\Classes\CLSID\{86ca1aa0-34aa-4e8b-a509-50c905bae2a2}\InprocServer32` with an empty default value; it affects every program's entries). Add the index row and the rows in the AGENTS module table.
- [ ] **Step 8: Run `uv run pytest cli` and `make docs-check`.** Expected: PASS. Commit: `feat(be): add convertly integrate`.

### Task 5: Gathering files

**Files:**
- Create: `integrate/gather.py`
- Test: `src/backend/cli/tests/integrate/test_gather.py`

**Interfaces (produces):**
- `gather.hand_over(folder: Path, file: str) -> None`
- `gather.collect(folder: Path, *, quiet: float = 0.5, limit: float = 10, stale: float = 60) -> list[str]`: the files this process must convert, in arrival order; empty when another process has them.
- `gather.gather(name: str, file: str) -> list[str]`: both, in `cache_dir() / "clicks" / name`; `[file]` when the folder cannot be written.

- [ ] **Step 1: Write the failing tests.** With real processes (`pytest.mark.slow`): 20 started at once on one folder return 20 files from all of them together, each file exactly once, and one process has them all when `quiet=2`; a process killed while it holds the lock blocks nobody. In process: two names never mix; a path older than `stale` is dropped; `gather` returns `[file]` when `clicks` is a file; a path with `żółć` and a space survives; a file handed over just after the lock is released (monkeypatch the release) is collected. `import convertly_cli.integrate.gather` in a fresh interpreter loads none of `HEAVY` from `test_entry.py`.
- [ ] **Step 2: Run them.** `uv run pytest cli/tests/integrate/test_gather.py -n 0`. Expected: FAIL.
- [ ] **Step 3: Implement.** One UTF-8 file per path, written under a temporary name and renamed; the lock is an open file locked with `msvcrt.locking` or `fcntl.flock`, never deleted. The order of steps in `collect` is what makes it lose nothing:

```
taken = []
while there are files in the folder:
    try the lock; if another process has it: return taken   (it will see the files)
    wait until no file arrived for `quiet`, or `limit` passed
    read and delete every file, add the fresh ones to taken
    release the lock                                        (then look again)
return taken
```

- [ ] **Step 4: Run the tests 20 times** (`for i in $(seq 20); do uv run pytest cli/tests/integrate/test_gather.py -n 0 -q || break; done`). Expected: PASS every time. Commit: `feat(be): gather the files of one right-click`.

### Task 6: `convertlyw`

**Files:**
- Create: `integrate/windowless.py`, `integrate/console.py`
- Modify: `src/backend/cli/pyproject.toml` (`[project.gui-scripts] convertlyw = "convertly_cli.integrate.windowless:main"`), `src/backend/core/convertly_core/framework/process.py`
- Test: `src/backend/cli/tests/integrate/test_windowless.py`, `src/backend/core/tests/framework/test_process.py`

**Interfaces:**
- Consumes: `gather.gather` (Task 5), `notify.show`, `Notice`, `NO_WINDOW_VAR` (Task 2), `app.cli`, `app.after_run` (Task 4).
- Produces: `windowless.main(argv: list[str] | None = None) -> None`, for `TARGET FILE` or `--pick FILE`; `console.main(argv: list[str] | None = None) -> None`, for the path of a JSON list of files, which it reads and deletes.

- [ ] **Step 1: Write the failing tests**, with `gather` and `notify.show` replaced where a test does not need them:
  - `main(["png", str(jpg)])` writes `photo.png` and shows one "Converted to PNG" notice.
  - It works with `sys.stdout` and `sys.stderr` set to None.
  - A `convertly.toml` with `max_input_size = 1` next to the file has no effect: run in a fresh process started in that folder.
  - An existing `photo.png` stays byte for byte, and the notice is an error that names it.
  - A file that no longer exists gives an error notice with its name. An unexpected exception inside `convert` gives one too.
  - When `gather` returns `[]`, nothing runs and `convertly_cli.app` is not imported (fresh process).
  - `--pick` starts one `console` process, with every file in its list.
  - `console.main` runs `convert FILE...` without `-t`, then waits for Enter, also after a failure.
  - The log is `right-click.log` in `cache_dir()`, and starts again once it passes 1 MB.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement `windowless.main`** in this order: null streams, `os.chdir(Path.home())`, `NO_WINDOW_VAR`, gather, and only then import the app. It calls `app.cli.main([...], standalone_mode=False)` with `convert FILES -t TARGET --notify --log-file LOG`. `SystemExit` means `convert` already notified; any other exception is logged and shown as an error notice. `app.after_run` runs in a `finally`.
- [ ] **Step 4: Implement `console`.** Start it with `python.exe` next to `sys.executable`, `-m convertly_cli.integrate.console LIST` and `CREATE_NEW_CONSOLE`. The list goes through a file because 100 long paths do not fit on a command line.
- [ ] **Step 5: Keep tools windowless.** In `process.py`, the Windows flags of `_start` and of `taskkill` gain `CREATE_NO_WINDOW`. Test: the flag is passed to `Popen` (Windows only).
- [ ] **Step 6: Run `uv sync --all-extras`, `uv run pytest cli core` and `make check`.** Expected: PASS. Commit: `feat(be): convert from the right-click menu without a window`.

### Task 7: Check it on Windows 11

- [x] **Step 1: The user runs** `make install-cli`, then `convertly integrate install`, in their own terminal.
- [x] **Step 2: Check each one:** a JPEG becomes a PNG next to it, with one notification from "Convertly" and no window; ten files give one notification; 100 files work; an existing output and a broken image give a readable error; "Other..." opens the picker and waits for Enter; `uv run convertly formats` from the repository leaves the menu's commands unchanged.
- [x] **Step 3: `convertly integrate uninstall`,** then `reg query HKCU\Software\Classes /s /f Convertly`. Expected: no matches.
- [x] **Step 4: Fix what failed,** test first. Put real output in `docs/cli/integrate.md`, set the spec and this plan to `Done`, and commit: `docs(be): finish the right-click guide`.

Result (2026-12-17, the user on Windows 11): install, one file, ten files, 100 files, the error notices, "Other..." and `uninstall` all worked, and `reg query` found nothing.

### Added after Task 7

The user asked for two more things after trying the menu, built and reviewed the same way:

- [x] **A start notice:** `--notify` says "Converting N files to X" when the run starts; on Windows the end notice replaces it.
- [x] **Ctrl+Z in Explorer:** a click's outputs are put back with one shell copy that Explorer records, so one Ctrl+Z removes them. Checked by the user: start notice, Ctrl+Z for one and ten files, a repeated click, two clicks at once.
