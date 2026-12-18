# Right-click conversion on macOS Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-18 | 2026-12-18 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `convertly integrate install` on macOS adds one Finder Quick Action, "Convert with Convertly…", that asks for a format and converts every selected file in one run with the usual two notices; `uninstall` removes it and everything it needed.

**Architecture:** A new `MacMenu` (`integrate/macos.py`) implements the existing `Integration` protocol by writing one Automator workflow bundle into `~/Library/Services`; its shell script only runs `convertlyw --choose "$@"`. `convertlyw --choose` detects each file's format, offers the targets all files share in a native `choose from list` dialog (via `osascript`, labels as arguments), then runs the same `convert` a Windows click runs, without `--undoable`. `installed.py` and `command.py` pick the menu per platform.

**Tech Stack:** Python 3.14, Click/rich-click, `plistlib`, `osascript`, pytest. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-17-right-click-macos-design.md`

## Global Constraints

- Everything is written for the current user only: `~/Library/Services/Convert with Convertly.workflow`; no admin rights.
- Menu title: `Convert with Convertly…` (U+2026). Dialog title `Convertly`, OK button `Convert`, prompt `Convert N files to:` (`Convert photo.jpg to:` for one file).
- Formats, labels and targets come from core's catalog; no format list in the CLI. The list is not cut to `MAX_TARGETS`.
- User text (file names, labels, the program path) reaches another program as data: argv for `osascript`, `shlex.quote` in the shell script. Never inside AppleScript text.
- Linux keeps exiting `2`, with the message `right-click integration supports only Windows and macOS for now`.
- A failed `pbs`, notice or refresh never changes the result of an install, uninstall or conversion.
- CI is Linux only: every new test runs there (the Mac parts are injected or faked). `make check` green: ruff, strict ty, pytest, docs headers.
- Commits: `feat(be)`, `test(be)`, `docs(be)`, body ending `Refs #43`, no attribution lines, never `--no-verify`.
- The `integrate` rows in `src/backend/AGENTS.md` change with the code they describe.

## Review Focus

1. File names with spaces, quotes, `$`, non-ASCII or a leading `-` reach `convert` unchanged and the dialog shows them safely. Test: Task 3 (`test_choose_passes_odd_names_as_data`).
2. A program path with spaces or quotes (`/Users/Jane O'Neil/…`) still runs from the Quick Action. Test: Task 1 (`test_the_script_quotes_the_program`).
3. `osascript` is missing or fails (exit ≠ 0): one error notice, not silence; only exit 0 with empty output is a cancel. Test: Task 3 (`test_a_list_that_cannot_open_is_one_error_notice`).
4. A selected file is gone or unreadable at click time: the notice names it. Test: Task 3 (`test_an_unreadable_file_is_named`).
5. `~/Library/Services` does not exist yet, or the bundle has extra or missing files (a user edited it in Automator): `install` writes a clean bundle, `uninstall` removes it whole. Test: Task 1 (`test_write_replaces_an_edited_bundle`, `test_install_creates_the_services_folder`).

## Files

| File (under `src/backend/cli/`) | Change |
|:--|:--|
| `convertly_cli/integrate/macos.py` | **new**: `MacMenu`, the bundle's two plists, `pbs` refresh |
| `convertly_cli/integrate/installed.py` | `Values` moves here; `program()` per platform; `current()` returns `MacMenu` on `darwin` |
| `convertly_cli/integrate/windows.py` | imports `Values` from `installed` |
| `convertly_cli/integrate/menu.py` | `common_entries(sources)` for the dialog |
| `convertly_cli/integrate/windowless.py` | `--choose FILE...`, the Homebrew `PATH`, `_convert(..., undoable=)` |
| `convertly_cli/integrate/command.py` | macOS output and JSON, the new Linux message, help texts |
| `tests/integrate/test_macos.py` | **new** |
| `tests/integrate/test_menu.py`, `test_windowless.py`, `test_command.py`, `test_installed.py` | new cases |
| `docs/cli/integrate.md`, `src/backend/AGENTS.md` | macOS |

---

### Task 1: The Quick Action bundle (`MacMenu`)

**Files:**
- Create: `convertly_cli/integrate/macos.py`, `tests/integrate/test_macos.py`
- Modify: `convertly_cli/integrate/installed.py` (only: move `type Values = dict[str, dict[str, str]]` here, outside `TYPE_CHECKING`, with a docstring saying each integration defines its keys), `convertly_cli/integrate/windows.py` (import it from there)

**Interfaces:**
- Produces:
  - `TITLE = "Convert with Convertly…"`, `BUNDLE = "Convert with Convertly.workflow"`, `CHOOSE = "--choose"` in `macos.py` (`windowless` imports `CHOOSE`; `macos.py` must stay importable without Click or the registry: it imports `menu.build_menu` only inside `entries`).
  - `class MacMenu(services: Path, command: Path, pbs: Callable[[], None] = update_services)`: `entries() -> Values`, `write(values: Values) -> None`, `remove() -> list[str]`, `present() -> bool`, property `bundle -> Path` (`services / BUNDLE`).
  - `def update_services() -> None`: runs `/System/Library/CoreServices/pbs -update` (argument list, `timeout=10`, `check=True`).
  - `Values` for `MacMenu`: `{"Contents/Info.plist": {"": <xml text>}, "Contents/document.wflow": {"": <xml text>}}`.

- [ ] **Step 1: Write the failing tests** in `tests/integrate/test_macos.py`, with a fixture `mac(tmp_path)` → `MacMenu(tmp_path / "Library" / "Services", Path("/Users/Jane O'Neil/.local/bin/convertlyw"), pbs=<recorder>)`:
  - `test_entries_are_the_two_plists`: keys are exactly the two paths above; both parse with `plistlib.loads`.
  - `test_info_plist_offers_the_action_in_finder_for_files`: `NSServices[0]` has `NSMenuItem == {"default": TITLE}`, `NSMessage == "runWorkflowAsService"`, `NSRequiredContext == {"NSApplicationIdentifier": "com.apple.finder"}`, `NSSendFileTypes == ["public.data"]`.
  - `test_the_script_quotes_the_program`: the single action's `COMMAND_STRING` equals `f"exec {shlex.quote(str(program))} --choose \"$@\""`, and running that string with `sh -c` against a stub program at a path with a space and a quote (`tmp_path / "Jane O'Neil" / "convertlyw"`, a script that prints its argv) receives `["--choose", "a b.jpg", "-x.png"]` (skip on Windows).
  - `test_the_workflow_takes_files_as_arguments`: `inputMethod == 1` (as arguments), `shell == "/bin/sh"`, `workflowMetaData["workflowTypeIdentifier"] == "com.apple.Automator.servicesMenu"`, `serviceInputTypeIdentifier == "com.apple.Automator.fileSystemObject"`, `serviceApplicationBundleID == "com.apple.finder"`, `ActionBundlePath == "/System/Library/Automator/Run Shell Script.action"`.
  - `test_no_entries_without_converters`: with `build_menu` patched to `{}`, `entries() == {}`.
  - `test_install_creates_the_services_folder`: `write(entries())` on a missing `services` writes both files with exactly the entry text, `present()` is True, `pbs` called once.
  - `test_write_replaces_an_edited_bundle`: an extra `Contents/Resources/x` and a changed `document.wflow` are gone after `write`.
  - `test_remove_deletes_the_whole_bundle`: returns `[str(bundle)]`, the folder is gone, `services` itself stays, `pbs` called; a second `remove()` returns `[]`.
  - `test_a_failing_pbs_is_logged_and_ignored`: `pbs` raising `OSError` or `subprocess.CalledProcessError` → `write` and `remove` still succeed, a debug record is logged.
- [ ] **Step 2: Run** `uv run pytest cli/tests/integrate/test_macos.py -q` → fails on the missing module.
- [ ] **Step 3: Implement `macos.py`.** Build both plists as dicts and serialize with `plistlib.dumps(..., fmt=FMT_XML).decode()`. Copy the remaining `document.wflow` keys (`AMApplicationBuild`, `actions[0].action.ActionParameters` with `CheckedForUserDefaultShell`, `source`, …) from a Quick Action that Automator saves with "Workflow receives current **files or folders** in **Finder**" and one "Run Shell Script" action, pass input "as arguments"; until someone saves one on a Mac, write it from Automator's known format with fixed UUIDs, and let the Mac check in Task 5 compare it with a real save (a sample goes into the tests only if it comes from a real Mac). `write` removes the existing bundle (`shutil.rmtree`), writes each file (parents created, UTF-8, LF), then calls `_refresh()`, which wraps `pbs` in `try/except Exception` with `logger.debug`. `remove` likewise.
- [ ] **Step 4: Run** the same command → all pass; `uv run pytest cli/tests/integrate -q` still green (the `Values` move).
- [ ] **Step 5: Commit** `feat(be): write a finder quick action for the right-click menu`.

### Task 2: Install and uninstall on macOS

**Files:**
- Modify: `convertly_cli/integrate/installed.py`, `convertly_cli/integrate/command.py`
- Test: `tests/integrate/test_installed.py`, `tests/integrate/test_command.py`

**Interfaces:**
- Consumes: `MacMenu`, `BUNDLE`, `TITLE` (Task 1).
- Produces: `program() -> Path` names `convertlyw.exe` on `win32`, `convertlyw` elsewhere (same folder rules as now); `current()` returns `MacMenu(Path.home() / "Library" / "Services", program())` on `darwin`, `WindowsMenu` on `win32`, else None.

- [ ] **Step 1: Write the failing tests.**
  - `test_installed.py`: `test_the_program_has_no_exe_off_windows` (monkeypatch `sys.platform = "darwin"`: name is `convertlyw`); `test_current_is_a_mac_menu_on_macos` (darwin, `HOME` in `tmp_path`: `isinstance(current(), MacMenu)` and its `bundle == home / "Library/Services" / BUNDLE`); rename `test_current_is_none_off_windows` to `test_current_is_none_on_linux`.
  - `test_command.py`, with a fixture `macos` that patches `installed.current` to a `MacMenu` in `tmp_path` and `installed.program` to an existing file:
    - `test_install_on_macos_says_where_the_action_is`: exit 0, stdout lines exactly `Added "Convert with Convertly…" to Finder's Quick Actions.` and `Right-click files, then Quick Actions > Convert with Convertly…`; the bundle exists; the record exists.
    - `test_install_json_on_macos`: `{"workflow": str(bundle), "command": str(program)}`.
    - `test_uninstall_on_macos_removes_the_bundle_and_record`: `Removed "Convert with Convertly".`, bundle and record gone; again → `Nothing to remove.`
    - `test_refresh_rewrites_the_action_when_the_program_moved` (record from one program path, `current` with another → bundle's script names the new one).
    - Change the existing "not Windows" test: `current` → None gives exit 2 and `Error: right-click integration supports only Windows and macOS for now`.
- [ ] **Step 2: Run** `uv run pytest cli/tests/integrate/test_installed.py cli/tests/integrate/test_command.py -q` → the new ones fail.
- [ ] **Step 3: Implement.** `installed.program`: one `_PROGRAM` name chosen by `sys.platform`. `installed.current`: add the `darwin` branch (import inside). `command.install`: after a successful install, `isinstance(menu, MacMenu)` picks the macOS text and JSON; the Windows branch is unchanged. Group help: `Convert files from the right-click menu of Windows Explorer or macOS Finder.`; install help: `Add "Convert with Convertly" to the right-click menu, for your user only.`
- [ ] **Step 4: Run** the same command → pass.
- [ ] **Step 5: Commit** `feat(be): install the right-click menu on macos`.

### Task 3: `convertlyw --choose FILE...`

**Files:**
- Modify: `convertly_cli/integrate/menu.py`, `convertly_cli/integrate/windowless.py`
- Test: `tests/integrate/test_menu.py`, `tests/integrate/test_windowless.py`

**Interfaces:**
- Consumes: `CHOOSE` (Task 1), `Entry`, `_rank` (menu.py), `detect_format` (`convertly_core.formats.detection`).
- Produces:
  - `menu.common_entries(sources: Sequence[str]) -> tuple[Entry, ...]`: the available targets every source has, minus every source's own format (an in-place result would only fail), ranked by `_rank(sources[0], t)`, not cut. Empty when any source has none.
  - `windowless.HOMEBREW_PATHS = ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin")`
  - `windowless._extend_path() -> None`, `windowless._ask_format(files: Sequence[str], entries: Sequence[Entry]) -> str | None` (the chosen target; None on cancel), `windowless._choose(files: list[str]) -> None`, `windowless._convert(files, target, *, undoable: bool = True)`.

- [ ] **Step 1: Write the failing tests.**
  - `test_menu.py`: `test_common_entries_are_the_shared_targets` (with the catalog patched like the existing menu tests: `["jpg", "webp"]` gives the targets both have, without `jpg` or `webp` even though `webp` → `webp` exists); `test_common_entries_are_not_cut` (more than `MAX_TARGETS` targets all returned); `test_no_common_entries_for_an_unconvertible_source`.
  - `test_windowless.py` (osascript faked by patching `subprocess.run` inside `windowless`, notices recorded as the existing tests do, conversion stubbed):
    - `test_choose_converts_every_file_with_the_picked_format`: `main(["--choose", a, b])` with osascript printing the `PNG` label → one `convert` with `-t png --notify --literal --quiet` and no `--undoable`, both absolute paths after `--`.
    - `test_choose_with_two_arguments_is_not_a_target`: `["--choose", a]` goes to the chooser, never to `_spool_name`.
    - `test_choose_passes_odd_names_as_data`: a file `-a b'c"$x é.jpg`: osascript argv has the prompt and labels as separate items after the script, the AppleScript text contains no file name, and `convert` gets the name unchanged.
    - `test_cancel_is_quiet`: osascript exit 0, empty stdout → no convert, no notice.
    - `test_a_list_that_cannot_open_is_one_error_notice`: osascript exit 1, and `FileNotFoundError` → one error notice `Convertly cannot run` / `Could not convert …` with body `could not show the list of formats: …`.
    - `test_no_common_format_is_one_error_notice`: body `these files have no format in common`.
    - `test_an_unconvertible_file_is_named`: one file with no targets → body `convertly cannot convert notes.xyz`.
    - `test_an_unreadable_file_is_named`: a missing path → body names the file (`photo.jpg: …`).
    - `test_homebrew_folders_are_added_on_macos`: darwin, `PATH=/usr/bin:/bin`, `/opt/homebrew/bin` reported as existing (patch `os.path.isdir`) → `PATH == "/usr/bin:/bin:/opt/homebrew/bin"`; a folder already on `PATH` is not added twice; on linux nothing changes.
- [ ] **Step 2: Run** `uv run pytest cli/tests/integrate/test_menu.py cli/tests/integrate/test_windowless.py -q` → new ones fail.
- [ ] **Step 3: Implement.**
  - `main`: `case [str() as flag, *rest] if flag == CHOOSE and rest:` comes **before** `case [target, file]`; it makes every file absolute, `os.chdir(Path.home())`, then `_choose(files)`. Errors still end in `_report`.
  - `_choose`: `_extend_path()` (darwin only), detect each file (`detect_format`; `OSError`/`ValueError` → `_RefusedError(f"{name}: {reason}")`), `common_entries`, the refusals above, `_ask_format`, then `_convert(files, target, undoable=False)`.
  - `_ask_format`: argv `["osascript", "-e", line, ..., prompt, *labels]` with the script below; `timeout=None` (the user takes their time), `capture_output=True`, `text=True`. Exit ≠ 0 or `OSError` → `_RefusedError("could not show the list of formats: …")` (stderr's last line). Empty stdout → None. Map the returned label back to its target; two equal labels fall back to `f"{label} ({target})"` in the list.
    ```applescript
    on run argv
    set picked to choose from list (items 2 thru -1 of argv) with title "Convertly" with prompt (item 1 of argv) OK button name "Convert"
    if picked is false then return ""
    return item 1 of picked
    end run
    ```
    If the human check shows the dialog behind Finder, add `activate` as the first line of `run` (never `tell application …`).
  - `_convert`: append `--undoable` only when `undoable`.
- [ ] **Step 4: Run** the same command, then `uv run pytest cli/tests -q` → pass.
- [ ] **Step 5: Commit** `feat(be): pick the format from a list on macos`.

### Task 4: Docs

**Files:**
- Modify: `docs/cli/integrate.md`, `src/backend/AGENTS.md` (rows `integrate/command.py`, `integrate/installed.py`, `integrate/menu.py`; new row `integrate/macos.py`; `windowless` mentions `--choose`)

- [ ] **Step 1:** `integrate.md`: intro says Windows Explorer and macOS Finder; the Linux error line shows the new message; a `## macOS` section: install (same commands, the two output lines), where the action is (right-click → Quick Actions; also the Services menu), what a click does (the list, every selected file in one run, two notices, Cancel does nothing, folders not offered), differences from Windows (a list instead of a submenu, no Cmd+Z, no "Other..."), the one-time Allow prompts (notifications for Script Editor; Desktop/Documents/Downloads access), "checked on macOS N" left as `<version>` for Task 5; uninstall removes `~/Library/Services/Convert with Convertly.workflow`.
- [ ] **Step 2:** Run `make docs-check` and `make check` from the repo root → green.
- [ ] **Step 3: Commit** `docs(be): describe the right-click menu on macos`.

### Task 5: Human check on the Mac and the PR

- [ ] **Step 1:** Push the branch (`git push -u origin denys/feat/cli/right-click-unix`) and open a draft PR (`feat(be): convert files from the finder quick actions menu`), template filled, `Refs #43`, with the design's five-step Mac checklist as unchecked boxes.
- [ ] **Step 2:** The user runs the checklist on their Mac (`uv tool install --reinstall "git+https://github.com/LilConsul/convertly@denys/feat/cli/right-click-unix#subdirectory=src/backend/cli"` or the README's way, then `convertly integrate install`), and reports the macOS version, a screenshot of the list, and anything that failed. Fix failures test-first in the owning task's files.
- [ ] **Step 3:** Fill in the version and the screenshot (`docs/cli/img/integrate-macos-list.png`) in `integrate.md`; spec and plan status → `Done`; `make check` green; commit `docs(be): record the macos check of the right-click menu`; mark the PR ready.
