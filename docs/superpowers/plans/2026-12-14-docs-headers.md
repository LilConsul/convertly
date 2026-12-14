# Docs Headers Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-14 | 2026-12-14 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every page in the five docs folders carries `| Status | Created | Updated | Owner |`, whose dates a pre-commit hook writes from git and CI validates.

**Architecture:** One stdlib-only script, `.github/scripts/docs_headers.py`: pure functions (parse, validate, fix dates) plus thin git helpers and a CLI with a hook mode and `--check`. A one-off backfill (not committed) converts the existing pages, then the hook, Make target, CI job and `AGENTS.md` rule are wired in.

**Tech Stack:** Python 3.14 stdlib, pytest (from the backend workspace), pre-commit, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-14-docs-headers-design.md`

## Global Constraints

- Folders: `docs/info/`, `docs/howto/`, `docs/cli/`, `docs/superpowers/specs/`, `docs/superpowers/plans/`; `*.md` only.
- Header columns, in order: `Status`, `Created`, `Updated`, `Owner`; separator row `|:--|:--|:--|:--|`; right after the `#` title line and one blank line.
- Statuses: `info`/`howto`/`cli`: `Draft`, `Planned`, `Current`, `Outdated`. `superpowers`: `Draft`, `Approved`, `Done`, `Superseded`.
- Dates `YYYY-MM-DD`. `Created` is filled only when missing or not a date, from `git log --follow --diff-filter=A`, else today; never rewritten. `Updated` becomes today only when the page differs from `HEAD` ignoring the two date cells.
- Owner: a markdown link to `https://github.com/<login>`.
- Never invent Status or Owner; a page without a header fails with the header to add.
- Stdlib only; run as `uv run --project src/backend --frozen python .github/scripts/docs_headers.py`.
- LF line endings and UTF-8 on read and write (`newline=""` is not enough on Windows: read bytes/`newline="\n"` and write with `newline="\n"`).
- Commits: Conventional Commits, no scope for repo-wide (`feat: ...`, `docs: ...`, `ci: ...`).

## Review Focus

- A page edited only in its date cells (e.g. someone hand-types a date): Updated must not jump to today from that alone; Task 1 test `test_only_date_cells_changed_keeps_updated`.
- `pre-commit run --all-files` on an unchanged tree: rewrites nothing, exit 0; Task 1 test `test_main_hook_mode_unchanged_tree_is_noop`.
- A renamed page: Created follows the rename (`--follow`) instead of becoming today; Task 1 test `test_first_added_follows_rename`.
- Table cells with extra spaces or no trailing pipe (`| Current|2026-01-01 |...`): parsed, then rewritten in canonical form; Task 1 test `test_parse_tolerates_spacing`.
- A brand-new, never-committed page: Created and Updated both today, no git error; Task 1 test `test_new_file_gets_today`.

---

### Task 1: The header script

**Files:**
- Create: `.github/scripts/docs_headers.py`
- Test: `.github/scripts/test_docs_headers.py`

**Interfaces:**
- Produces:
  - `FOLDERS: tuple[str, ...]` (the five folder prefixes) and `statuses_for(path: str) -> frozenset[str]`
  - `@dataclass(frozen=True) class Header: status: str; created: str; updated: str; owner: str; line: int` (`line` = index of the values row)
  - `parse_header(text: str) -> Header | None`
  - `validate(path: str, text: str) -> list[str]` (error strings, empty when valid)
  - `fix_dates(text: str, *, head_text: str | None, first_added: date | None, today: date) -> str`
  - `head_version(path: str) -> str | None` (`git show HEAD:<path>`, None when absent)
  - `first_added(path: str) -> date | None` (last line of `git log --follow --diff-filter=A --format=%as -- <path>`)
  - `main(argv: list[str] | None = None) -> int`: positional files (hook mode) or `--check` (no files → every page in `FOLDERS`); exit 1 when it changed a file or found an error.

- [ ] **Step 1: Write the failing tests**

Pure-function tests use strings; git tests use a `tmp_path` repo fixture (`git init`, set user name/email, commit) and `monkeypatch.chdir`. Header sample:

```python
OK = "# T\n\n| Status | Created | Updated | Owner |\n|:--|:--|:--|:--|\n| Current | 2026-11-30 | 2026-12-13 | [D](https://github.com/LilConsul) |\n\nBody\n"
TODAY = date(2026, 12, 14)

def test_parse_ok(): assert parse_header(OK) == Header("Current", "2026-11-30", "2026-12-13", "[D](https://github.com/LilConsul)", 4)
def test_parse_tolerates_spacing(): ...  # "|Current|2026-11-30 | 2026-12-13|[D](https://github.com/x)" parses
def test_parse_missing_header_is_none(): assert parse_header("# T\n\nBody\n") is None
def test_validate_ok(): assert validate("docs/info/a.md", OK) == []
def test_validate_superpowers_status(): assert validate("docs/superpowers/specs/a.md", OK)  # "Current" not allowed there
def test_validate_missing_header_shows_template(): assert "| Status | Created | Updated | Owner |" in validate("docs/info/a.md", "# T\n\nBody\n")[0]
def test_validate_bad_date_and_order(): ...  # "2026-13-01" and Created > Updated each give an error
def test_validate_owner_not_link(): ...  # owner "Denys" -> error
def test_body_changed_sets_updated_today(): assert parse_header(fix_dates(OK.replace("Body", "New"), head_text=OK, first_added=None, today=TODAY)).updated == "2026-12-14"
def test_unchanged_keeps_updated(): assert fix_dates(OK, head_text=OK, first_added=None, today=TODAY) == OK
def test_only_date_cells_changed_keeps_updated(): ...  # head has 2026-12-01 in Updated, working copy 2026-12-13, body same -> stays 2026-12-13
def test_status_flip_sets_updated_today(): ...
def test_created_filled_from_git_when_missing(): ...  # Created cell "" with first_added=date(2026,11,1) -> "2026-11-01"
def test_created_never_rewritten(): ...  # valid Created stays even if first_added differs
def test_new_file_gets_today(): ...  # head_text=None, first_added=None, Created "" -> both "2026-12-14"
def test_fix_writes_canonical_row(): ...  # spaced row comes back as "| Current | ... |"
def test_first_added_follows_rename(git_repo): ...  # add a.md, commit dated 2026-11-01 (GIT_AUTHOR_DATE/GIT_COMMITTER_DATE), git mv to b.md, commit -> first_added("b.md") == date(2026,11,1)
def test_head_version_absent(git_repo): assert head_version("nope.md") is None
def test_main_hook_mode_unchanged_tree_is_noop(git_repo): ...  # committed valid page -> main([path]) == 0, file bytes identical
def test_main_hook_mode_fixes_and_fails(git_repo): ...  # edit body -> main([path]) == 1, Updated == today
def test_main_check_reports_errors(git_repo): ...  # page without header in docs/info -> main(["--check"]) == 1, file untouched
```

- [ ] **Step 2: Run and see them fail**

Run: `uv run --project src/backend --frozen pytest .github/scripts -q -p no:cacheprovider`
Expected: collection error / ImportError for `docs_headers` (add `sys.path` insert of the test's folder in the test module).

- [ ] **Step 3: Implement `.github/scripts/docs_headers.py`**

Date-insensitive comparison: replace the Created and Updated cells of both texts with empty strings (via `parse_header`), then compare. `fix_dates` rebuilds only the values row; everything else byte-identical. `main` reads/writes UTF-8 with `newline="\n"`, prints `docs_headers: <path>: <error>` per error and `docs_headers: updated <path>` per fix, uses `date.today()`. Hook mode skips paths outside `FOLDERS`. A module docstring says what the hook does and how to run it by hand.

- [ ] **Step 4: Run the tests and see them pass**

Same command. Expected: all pass. Also `uv run --project src/backend --frozen ruff check .github/scripts` and `ruff format --check .github/scripts`: clean.

- [ ] **Step 5: Commit**

`git add .github/scripts && git commit -m "feat: add a docs header tool that writes dates from git"`

### Task 2: Backfill every page

**Files:**
- Modify: the 14 pages in `docs/info/`, `docs/howto/`, `docs/cli/`; the pages in `docs/superpowers/specs/` and `docs/superpowers/plans/`.
- A one-off script in the session scratchpad, not committed.

**Interfaces:**
- Consumes: `first_added`, `validate`, `main(["--check"])` from Task 1.

- [ ] **Step 1: Run the backfill**

For the 14 existing headers: columns become `Status | Created | Updated | Owner`, Status, Updated and the `Design by` link carried over unchanged, Created = `first_added(path)`.
For `superpowers/` pages: insert the header after the title. Status `Done` (all are merged on `master`), except this plan (`Approved` once the user approves it) and its spec (`Approved`). Created = `first_added`; Updated = `git log -1 --format=%as -- <path>`; Owner from the first git author: `Denys Shevchenko` → `[Denys Shevchenko](https://github.com/LilConsul)`, `Yehor Karabanov` → `[Yehor Karabanov](https://github.com/yehorkarabanov)`; any other author: stop and ask. Delete the `Date: YYYY-MM-DD` line (and a blank line it leaves doubled); keep every other preamble line.

- [ ] **Step 2: Check**

Run: `uv run --project src/backend --frozen python .github/scripts/docs_headers.py --check`
Expected: exit 0, no output. Spot-check `git diff --stat` (only header lines changed, `Date:` lines removed) and one diff per folder.

- [ ] **Step 3: Commit**

`git add docs && git commit -m "docs: backfill page headers with created dates from git"`

### Task 3: Wire it in and document the rule

**Files:**
- Modify: `.pre-commit-config.yaml`, `Makefile`, `.github/workflows/ci.yml`, `AGENTS.md`

- [ ] **Step 1: Pre-commit hook**

New `repo: local` section "Repo: docs headers" after the repo-wide hooks: `id: docs-headers`, `name: "[Repo] Docs headers"`, `entry: uv run --project src/backend --frozen python .github/scripts/docs_headers.py`, `language: unsupported`, `files: ^docs/(info|howto|cli|superpowers/(specs|plans))/.*\.md$`. A comment says it writes Created/Updated from git and fails when it changed a file (re-stage).

- [ ] **Step 2: Make target**

`docs-check` (in the Quality section and `make help`): runs the script's tests and `--check`; `check` depends on it.

- [ ] **Step 3: CI job**

In `changes`: new output and filter `docs: [*ci, docs/**, .github/scripts/**]`. New job `docs-headers`, `name: "[Shared] Docs headers"`, gated `if: github.event_name == 'pull_request' && needs.changes.outputs.docs == 'true'`, checkout + `astral-sh/setup-uv` pinned to the same SHA as the other jobs, then the same two commands as `make docs-check`. Same `actions/checkout` SHA as the others.

- [ ] **Step 4: AGENTS.md**

Rewrite the header rule in Working rules: the five folders; the new columns; the two Status sets; Created/Updated written by the `[Repo] Docs headers` hook (never by hand), Status and Owner by hand and changed in the same PR as the content; `make docs-check`. Add `.github/scripts/` to the Layout block.

- [ ] **Step 5: Verify**

Run: `uv run --project src/backend pre-commit run --all-files`
Expected: all pass, `[Repo] Docs headers` passes without changing a file. Then touch a body line in `docs/info/privacy.md`, stage it, run `pre-commit run docs-headers`: fails, Updated is today; restore the file.
Run: `make docs-check`. Expected: pass.

- [ ] **Step 6: Commit**

`git add .pre-commit-config.yaml Makefile .github/workflows/ci.yml AGENTS.md && git commit -m "ci: generate and check docs headers in pre-commit and CI"`
