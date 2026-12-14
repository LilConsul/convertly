# CLI Discovery PR 2: Tab Completion — Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-10 | 2026-12-10 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tab completion for `convertly` in bash, zsh, fish and PowerShell that only offers valid values (`--to` filtered by the input file, converter options, `formats` names), plus `convertly completion show|install [SHELL]`.

**Architecture:** A new `convertly_cli/completion/` folder. `values.py` holds the `shell_complete` callbacks that `convert`, `formats` and the group use; every value comes from core (`catalog`, `registry`, `CATEGORIES`). `powershell.py` is our own `click.shell_completion.ShellComplete` subclass, registered at import. `command.py` is the `completion` group (`show`, `install`); `install.py` holds the file and hook logic. Bash, zsh and fish use Click's own classes unchanged.

**Tech Stack:** Python 3.14, Click 8.5 `shell_completion`, rich-click, pytest + `click.testing.CliRunner`.

**Spec:** `docs/superpowers/specs/2026-12-08-cli-discovery-design.md`, sections 5.5–5.7, 7 ("CLI completion"), 8. Issue #40 (tab completion half).

## Global Constraints

- Python 3.14 style from `src/backend/AGENTS.md`: PEP 695, lazy annotations, `except A, B:`, `typing.override`, frozen slotted dataclasses, mccabe ≤ 10, strict `ty`, full ruff rule set.
- No format, category, converter or option name written by hand in the CLI. Shell names (`bash`, `zsh`, `fish`, `powershell`) are the one fixed list, defined once in `completion/command.py` as `SHELLS`.
- `prog_name="convertly"`, complete var `_CONVERTLY_COMPLETE`.
- Completion never raises into the shell, never prints errors, never prompts, never starts the wizard. Any error inside one of our `shell_complete` callbacks gives no items (logged at DEBUG). This is a process boundary, so `except Exception` is allowed there with a `# noqa: BLE001` and a reason.
- Completion is fast: one `--to` completion in-process under 1.5 s in CI (spec anti-goal: noticeably over ~300 ms on a dev machine).
- `install` says which files it wrote or changed and the exact line it added, and never adds the hook twice. Marker comment: `# convertly completion`.
- Files we create are UTF-8 with LF. Files we append to keep their encoding and newline style.
- Exit statuses from `EXIT_CODES`; errors through `Failure` / `Printer.fail`. Unknown shell → `usage` (2).
- Run backend commands from `src/backend`: `uv run pytest cli/tests -n 0`, `uv run ruff check --fix . && uv run ruff format .`, `uv run ty check`.
- Commits: `feat(be): …` / `test(be): …` / `docs: …`, body ending with `Refs #40`.

## Review Focus

1. A path with spaces or a single quote in it (`C:\Users\O'Brien\…`, `~/My Files/x.png`) → the hook line quotes it correctly for that shell (`shlex.quote` for bash/zsh, `''` doubling for PowerShell), and `--to` completion still detects a quoted file. (Task 4 `test_hook_line_quotes_awkward_paths`; Task 1 `test_to_with_quoted_file_with_space`.)
2. An existing PowerShell profile saved as UTF-16 LE or UTF-8 with BOM, or with CRLF line endings (Windows PowerShell 5.1 does this) → the hook is appended in the same encoding and newline style, the file stays loadable. (Task 4 `test_append_keeps_utf16_and_crlf`.)
3. zsh without `compinit` loaded (no oh-my-zsh) → the script still works: the zsh script we write starts with `(( $+functions[compdef] )) || { autoload -Uz compinit && compinit }`. (Task 3 `test_zsh_script_loads_compinit`.)
4. `--to` completion on a file that exists but is empty, unreadable, or not a known format, or a folder → falls back to every target format, no error text. (Task 1 `test_to_with_undetectable_file_offers_all_targets`.)
5. A broken completion callback (core raising) → the shell gets no items and exit 0-ish silence, never a traceback on stderr. (Task 1 `test_error_in_callback_gives_no_items`.)

---

### Task 0: Branch

- [ ] **Step 1:** `git switch -c feat/cli-completion master` (from the repo root). The untracked `test*.png` files in the root stay untracked; never commit them.

---

### Task 1: Dynamic values for bash/zsh/fish

**Files:**
- Create: `src/backend/cli/convertly_cli/completion/__init__.py` (empty docstring for now; Task 2 adds the PowerShell import)
- Create: `src/backend/cli/convertly_cli/completion/values.py`
- Modify: `src/backend/cli/convertly_cli/convert/command.py` (the `-t/--to` option)
- Modify: `src/backend/cli/convertly_cli/formats/command.py` (QUERY, `--from`, `--to`, `--group`, `--converter`)
- Modify: `src/backend/cli/convertly_cli/app.py` (`DefaultGroup.shell_complete`)
- Create: `src/backend/cli/tests/completion/__init__.py`, `src/backend/cli/tests/completion/test_values.py`
- Modify: `src/backend/cli/tests/conftest.py` (add `complete` helper)

**Interfaces:**
- Produces, in `completion/values.py`:
  - `type Callback = Callable[[click.Context, click.Parameter, str], list[CompletionItem]]`
  - `safe(fn: Callback) -> Callback` — wraps a callback: any `Exception` → `logger.debug(..., exc_info=True)` and `[]`.
  - `targets(ctx, param, incomplete) -> list[CompletionItem]` — for `convert -t/--to`.
  - `format_names_items(ctx, param, incomplete)` — every name and alias (`catalog.format_names()` keys).
  - `categories(ctx, param, incomplete)` — `CATEGORIES` keys.
  - `converters(ctx, param, incomplete)` — `registry.classes()` names.
  - `query(ctx, param, incomplete)` — format names + aliases + categories + converter names (deduplicated, sorted), then one `CompletionItem(incomplete, type="file")` so paths complete too (a QUERY may be a file).
  - `paths(incomplete: str) -> list[CompletionItem]` — `[CompletionItem(incomplete, type="file")]`.
  - All exported callbacks are already wrapped in `safe`. All filter by `value.startswith(incomplete.lower())` except the file item.
- Produces, in `tests/conftest.py`: `complete(line: str, shell: str = "bash") -> list[tuple[str, str]]` — runs `CliRunner().invoke(cli, [], prog_name="convertly", env={"_CONVERTLY_COMPLETE": f"{shell}_complete", "COMP_WORDS": line, "COMP_CWORD": str(cword)})` where `cword` is the index of the word under the cursor (`len(split)-1`, or `len(split)` when `line` ends with a space); for bash parses each output line `type,value`. Task 2 extends it for `powershell` (`type\tvalue\thelp`, no `COMP_CWORD`).

`targets` behaviour: `file = ctx.params.get("file")` (Click has bound it during the resilient parse). If it names an existing file and `detect_format` succeeds, offer `catalog.targets_for(source)` with `available` true, `help=target.converter`, canonical names only. Otherwise (no file, missing, folder, undetectable, `ConvertlyError`/`OSError`) offer every format that is some registered converter's target (`registry.classes()` → `cls.targets`), sorted. Reuse the detection rule of `_detect_source` in `convert/command.py` by moving it into `values.py` as `detect_source(file: str | Path | None) -> str | None` and importing it back into `convert/command.py` (avoids a circular import; `values.py` must not import `convert/`).

`DefaultGroup.shell_complete(ctx, incomplete)` (override): `super()` items, plus `paths(incomplete)` when `incomplete` does not start with `-` (a bare FILE runs `convert`).

- [ ] **Step 1: Write the failing tests** in `tests/completion/test_values.py`, each using `monkeypatch.chdir(tmp_path)` and the `png` fixture where a file is needed:

```python
def test_first_argument_offers_commands_and_files(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    items = complete("convertly ")
    assert ("plain", "formats") in items and ("plain", "convert") in items
    assert ("file", "") in items

def test_first_argument_option_offers_no_files():
    assert all(t != "file" for t, _ in complete("convertly --"))

def test_to_is_filtered_by_the_file(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    values = {v for _, v in complete("convertly photo.png -t ")}
    from convertly_core.framework.catalog import targets_for
    assert values == {t.format for t in targets_for("png") if t.available}

def test_to_after_explicit_convert_and_long_flag(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    assert ("plain", "jpg") in complete("convertly convert photo.png --to j")
    assert all(v.startswith("j") for _, v in complete("convertly convert photo.png --to j"))

def test_to_without_file_offers_every_target(): ...
    # values == sorted union of cls.targets over registry.classes()

def test_to_with_undetectable_file_offers_all_targets(tmp_path, monkeypatch):
    # empty file `x.png`, and a folder `d`: same set as the no-file case, stderr empty

def test_to_with_quoted_file_with_space(tmp_path, monkeypatch, png):
    # copy png to "my photo.png"; complete('convertly "my photo.png" -t ') == filtered set

def test_converter_options_after_to(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    assert ("plain", "--quality") in complete("convertly photo.png -t jpg --q")

def test_formats_query_offers_names_categories_converters_and_files():
    values = {v for _, v in complete("convertly formats ")}
    # contains a format, an alias ("jpeg"), a category ("image"), a converter name
    # (taken from registry.classes()[0].name), and ("file", "") is present

def test_formats_flags(): # --from/--to → format names; --group → categories; --converter → converter names

def test_error_in_callback_gives_no_items(monkeypatch):
    # monkeypatch catalog.targets_for / detect to raise RuntimeError
    r = CliRunner().invoke(cli, [], prog_name="convertly", env={...complete "convertly x.png -t "...})
    assert r.output == "" and r.exception is None or isinstance(r.exception, SystemExit)

def test_to_completion_is_fast(png, monkeypatch):
    complete("convertly photo.png -t ")  # warm-up: imports
    start = time.perf_counter(); complete("convertly photo.png -t ")
    assert time.perf_counter() - start < 1.5
```

Pick real names in assertions from core at test time (never hard-code `jpg` as "the" converter except where a registered image converter already guarantees it, as existing tests do).

- [ ] **Step 2:** `uv run pytest cli/tests/completion -n 0` → FAIL (`--to` gives nothing, first argument gives no file item).
- [ ] **Step 3:** Implement `completion/values.py` as specified above; add `shell_complete=values.targets` to the `-t/--to` option; add `shell_complete=` to `formats`' QUERY and four flags; add the `DefaultGroup.shell_complete` override.
- [ ] **Step 4:** `uv run pytest cli/tests -n 0` → all pass (existing `test_completion_does_not_run_the_wizard` included). Then ruff and `ty check` clean.
- [ ] **Step 5: Commit** `feat(be): complete --to, formats values and files in the cli`.

---

### Task 2: PowerShell completion class

**Files:**
- Create: `src/backend/cli/convertly_cli/completion/powershell.py`
- Modify: `src/backend/cli/convertly_cli/completion/__init__.py` (`from convertly_cli.completion import powershell as _powershell  # registers the class`)
- Modify: `src/backend/cli/convertly_cli/app.py` (import `convertly_cli.completion` so the class is registered before `cli.main` runs; Task 3's `cli.add_command(completion)` will do it too)
- Modify: `src/backend/cli/tests/conftest.py` (`complete(..., shell="powershell")`)
- Create: `src/backend/cli/tests/completion/test_powershell.py`

**Interfaces:**
- Produces: `class PowerShellComplete(ShellComplete)`, `name = "powershell"`, registered with `add_completion_class(PowerShellComplete)` at module import.
  - `get_completion_args(self) -> tuple[list[str], str]`: `words = split_arg_string(os.environ["COMP_WORDS"])`; drop `words[0]` (the program, as typed: `convertly`, `convertly.exe`, a path). If `COMP_WORDS` ends in whitespace, `incomplete = ""`, else `incomplete = words.pop()`. No `COMP_CWORD` (the script sends the line up to the cursor; deviation from spec 5.6, which leaves the script to the builder).
  - `format_completion(self, item) -> str`: `f"{item.type}\t{item.value}\t{item.help or ''}"`.
- `source_template` (exact copy; `%(...)s` filled by `source_vars()`; must run on Windows PowerShell 5.1, so no `?:` or `??`):

```powershell
Register-ArgumentCompleter -Native -CommandName %(prog_name)s -ScriptBlock {
    param($wordToComplete, $commandAst, $cursorPosition)
    $line = $commandAst.ToString()
    $upTo = $cursorPosition - $commandAst.Extent.StartOffset
    if ($upTo -lt $line.Length) { $line = $line.Substring(0, $upTo) }
    if ($line.Length -lt $cursorPosition - $commandAst.Extent.StartOffset) { $line += ' ' }
    $env:COMP_WORDS = $line
    $env:%(complete_var)s = 'powershell_complete'
    try { $items = @(& %(prog_name)s 2>$null) }
    finally { Remove-Item Env:%(complete_var)s, Env:COMP_WORDS -ErrorAction SilentlyContinue }
    foreach ($item in $items) {
        $type, $value, $help = $item -split "`t", 3
        if ($type -eq 'file' -or $type -eq 'dir') {
            [System.Management.Automation.CompletionCompleters]::CompleteFilename($wordToComplete)
        } else {
            if (-not $help) { $help = $value }
            [System.Management.Automation.CompletionResult]::new($value, $value, 'ParameterValue', $help)
        }
    }
}
```

(The second `if` covers the cursor after a trailing space, which `$commandAst.ToString()` drops.)

- [ ] **Step 1: Write the failing tests:**

```python
def test_powershell_completes_to(png, monkeypatch):
    monkeypatch.chdir(png.parent)
    items = complete("convertly photo.png -t ", shell="powershell")
    assert all(t == "plain" for t, _ in items) and items

def test_powershell_help_is_the_converter(png, monkeypatch):  # third field non-empty for --to items

def test_powershell_partial_word(png, monkeypatch):  # "convertly photo.png -t j" → only values starting with j

def test_powershell_drops_any_program_name(png, monkeypatch):  # "C:\\tools\\convertly.exe photo.png -t " same as above

def test_powershell_quoted_path_with_space(tmp_path, monkeypatch, png):  # '"my photo.png" -t ' works

def test_powershell_source_names_the_var():
    src = PowerShellComplete(cli, {}, "convertly", "_CONVERTLY_COMPLETE").source()
    assert "_CONVERTLY_COMPLETE" in src and "Register-ArgumentCompleter" in src and "%(" not in src
```

- [ ] **Step 2:** run → FAIL (`powershell` is not a known shell).
- [ ] **Step 3:** implement `powershell.py`, wire the imports.
- [ ] **Step 4:** `uv run pytest cli/tests -n 0`, ruff, `ty check` → clean.
- [ ] **Step 5: Commit** `feat(be): add powershell tab completion`.

---

### Task 3: `convertly completion show [SHELL]`

**Files:**
- Create: `src/backend/cli/convertly_cli/completion/command.py`
- Modify: `src/backend/cli/convertly_cli/app.py` (`cli.add_command(completion)`)
- Create: `src/backend/cli/tests/completion/test_command.py`

**Interfaces:**
- Produces, in `completion/command.py`:
  - `SHELLS: tuple[str, ...] = ("bash", "zsh", "fish", "powershell")`
  - `detect_shell(env: Mapping[str, str], *, windows: bool) -> str | None` — basename of `env["SHELL"]` without `.exe` if it is in `SHELLS`; else `"powershell"` when `windows` and `SHELL` is unset; else None.
  - `script(shell: str, root: click.Command) -> str` — `get_completion_class(shell)(root, {}, "convertly", "_CONVERTLY_COMPLETE").source()`; for `zsh`, prefixed with the line `(( $+functions[compdef] )) || { autoload -Uz compinit && compinit }`.
  - `completion` — a `rich_click.RichGroup` named `completion` with subcommands `show` and `install` (Task 4). Both take `SHELL` as `click.argument("shell", type=click.Choice(SHELLS), required=False)` (Choice gives its completion for free).
  - `resolve_shell(shell: str | None, printer: Printer) -> str` — the given shell, else `detect_shell(os.environ, windows=os.name == "nt")`, else `printer.fail(Failure("usage", "cannot tell which shell you use", [], list(SHELLS), "Name it: convertly completion show bash|zsh|fish|powershell"))`.
- `show` echoes `script(shell, ctx.find_root().command)` to stdout. Get the root from the context, never by importing `app` (circular).

- [ ] **Step 1: Write the failing tests:**

```python
@pytest.mark.parametrize("shell", SHELLS)
def test_show_prints_a_script(shell):
    r = run("completion", "show", shell)
    assert r.exit_code == 0 and "_CONVERTLY_COMPLETE" in r.stdout

def test_zsh_script_loads_compinit():
    assert run("completion", "show", "zsh").stdout.startswith("(( $+functions[compdef] ))")

@pytest.mark.parametrize(("env", "windows", "expected"), [
    ({"SHELL": "/bin/zsh"}, False, "zsh"),
    ({"SHELL": "/usr/bin/bash"}, True, "bash"),   # Git Bash on Windows
    ({}, True, "powershell"),
    ({}, False, None),
    ({"SHELL": "/bin/tcsh"}, False, None),
])
def test_detect_shell(env, windows, expected): ...

def test_show_without_detectable_shell_is_usage_error(monkeypatch):
    # delenv SHELL, patch os.name check (patch `command.detect_shell` to return None)
    r = run("completion", "show"); assert r.exit_code == 2 and "powershell" in r.output

def test_unknown_shell_argument_is_usage_error():
    assert run("completion", "show", "tcsh").exit_code == 2

def test_completion_completes_its_shells():
    assert {v for _, v in complete("convertly completion show ")} == set(SHELLS)

def test_subcommand_named_completion_is_not_a_file(tmp_path, monkeypatch):
    # a file called "completion" in cwd: `convertly completion show bash` still prints the script
```

- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** implement; register with `cli.add_command(completion)` in `app.py`.
- [ ] **Step 4:** full CLI tests, ruff, ty → clean. Also `test_help.py` still passes (the group's help now lists `completion`).
- [ ] **Step 5: Commit** `feat(be): add convertly completion show`.

---

### Task 4: `convertly completion install [SHELL]`

**Files:**
- Create: `src/backend/cli/convertly_cli/completion/install.py`
- Modify: `src/backend/cli/convertly_cli/completion/command.py` (the `install` subcommand)
- Create: `src/backend/cli/tests/completion/test_install.py`

**Interfaces:**
- Produces, in `completion/install.py`:
  - `MARKER = "# convertly completion"`
  - `@dataclass(frozen=True, slots=True) class Installed: shell: str; script: Path; hook_file: Path | None; hook_line: str | None; hook_added: bool`
  - `data_dir() -> Path` — `Path(click.get_app_dir("convertly"))` (patched in tests).
  - `powershell_profile() -> Path | None` — runs `pwsh -NoProfile -Command '$PROFILE.CurrentUserAllHosts'`, then `powershell` (5.1) if `pwsh` is not found; `subprocess.run(..., capture_output=True, text=True, timeout=10, check=False)`; None when neither runs or the output is empty (patched in tests).
  - `script_path(shell: str) -> Path` — bash/zsh/powershell: `data_dir() / f"completion.{ext}"` (`bash`, `zsh`, `ps1`); fish: `Path.home() / ".config/fish/completions/convertly.fish"`.
  - `hook(shell: str, script: Path) -> tuple[Path, str] | None` — `(~/.bashrc, f"source {shlex.quote(str(script))}")`, `(~/.zshrc, same)`, fish → None, powershell → `(powershell_profile(), f". '{str(script).replace(\"'\", \"''\")}'")`; raises `HookNotFoundError` (a local exception) when the profile is None.
  - `append_hook(file: Path, line: str) -> bool` — False if `MARKER` already in the file. Otherwise creates parent dirs, appends `MARKER` and `line` on their own lines (adding a newline first if the file does not end with one). Encoding: BOM `FF FE`/`FE FF` → `utf-16`; `EF BB BF` → `utf-8-sig`; else `utf-8`. Newline: `\r\n` if the existing text contains `\r\n`, else `\n`. A new file is UTF-8, LF.
  - `install(shell: str, source: str) -> Installed` — writes `source` to `script_path(shell)` (UTF-8, `newline="\n"`, parents created, always rewritten), then the hook.
- `install` subcommand: `SHELL` argument (as `show`) and `--json`. Text output, one line each:
  - `Wrote <script>`
  - `Added to <hook_file>: <hook_line>` or `<hook_file> already loads it` (nothing for fish)
  - `Restart your shell or run: <hook_line>` (fish: `source <script>`)
  - With `--json`: `{"shell", "script", "hook_file", "hook_added"}` (paths as strings, `hook_file` null for fish).
  - `HookNotFoundError` → `Failure("error", "cannot find your PowerShell profile", [], [], "Run 'convertly completion show powershell' and add it to your profile yourself.")`. `OSError` writing → `Failure("invalid_input", f"cannot write {path}: {err.strerror}", …)`.

- [ ] **Step 1: Write the failing tests** (fixture `home`: `monkeypatch.setenv("HOME", tmp_path)`, `setenv("USERPROFILE", tmp_path)`, patch `install.data_dir` → `tmp_path / "data"`, `install.powershell_profile` → `tmp_path / "Documents/PowerShell/profile.ps1"`):

```python
@pytest.mark.parametrize("shell", ["bash", "zsh", "powershell"])
def test_install_writes_script_and_hook_once(home, shell):
    first = run("completion", "install", shell, "--json")
    data = json.loads(first.stdout)
    assert Path(data["script"]).read_text() and data["hook_added"] is True
    hook = Path(data["hook_file"]).read_text(encoding="utf-8")
    second = json.loads(run("completion", "install", shell, "--json").stdout)
    assert second["hook_added"] is False
    assert Path(data["hook_file"]).read_text(encoding="utf-8") == hook
    assert hook.count(MARKER) == 1

def test_fish_needs_no_hook(home):  # script under ~/.config/fish/completions, hook_file None

def test_text_output_names_files_and_line(home):
    out = run("completion", "install", "bash").stdout
    assert "Wrote" in out and "source " in out and "Restart your shell" in out

def test_hook_line_quotes_awkward_paths(tmp_path):
    # bash: shlex.split(hook("bash", Path("/x/O'Brien dir/c.bash"))[1]) == ["source", "/x/O'Brien dir/c.bash"]
    # powershell: line == ". 'C:\\Users\\O''Brien\\c.ps1'"

def test_append_keeps_utf16_and_crlf(tmp_path):
    f = tmp_path / "profile.ps1"; f.write_bytes("Set-Alias x y\r\n".encode("utf-16"))
    assert append_hook(f, ". 'c.ps1'")
    text = f.read_bytes().decode("utf-16")
    assert text == f"Set-Alias x y\r\n{MARKER}\r\n. 'c.ps1'\r\n"

def test_append_adds_newline_to_unterminated_file(tmp_path):  # "alias ll=ls" → "alias ll=ls\n# convertly completion\nsource …\n"

def test_missing_powershell_profile_is_an_error(home, monkeypatch):
    # patch powershell_profile → None; exit 1, message names the profile, hint names `completion show`
```

- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** implement `install.py` and the subcommand.
- [ ] **Step 4:** full CLI tests, ruff, ty → clean.
- [ ] **Step 5: Commit** `feat(be): add convertly completion install`.

---

### Task 5: Docs and manual check

**Files:**
- Modify: `src/backend/AGENTS.md` (CLI modules table: rows for `completion/values.py`, `completion/powershell.py`, `completion/command.py`, `completion/install.py`; one rule line: "New params with a fixed set of values get a `shell_complete` from `completion/values.py`; values come from core.")
- Modify: `README.md` (under the `convertly formats` examples: `uv run convertly completion install   # tab completion for your shell (bash, zsh, fish, powershell)` and `convertly completion show bash`)
- Modify: `docs/superpowers/specs/2026-12-08-cli-discovery-design.md` section 5.6 only if the built script differs from the text (no `COMP_CWORD`): say so in one line.

- [ ] **Step 1:** edit the three files.
- [ ] **Step 2:** `make check` from the repo root → green.
- [ ] **Step 3: Manual check (record in the PR):** in PowerShell 7, `. ([scriptblock]::Create((uv run convertly completion show powershell | Out-String)))` in a fresh session, then `convertly test.png -t <Tab>` cycles only the png targets, `convertly test.png -t jpg --q<Tab>` gives `--quality`, `convertly formats im<Tab>` gives `image`. Same in Git Bash with `eval "$(convertly completion show bash)"`. zsh where available. Do not run `install` against the real home folder without the user's say-so.
- [ ] **Step 4: Commit** `docs: describe tab completion`.
