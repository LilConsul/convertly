"""Tests for docs_headers.py. Run: uv run --project src/backend --frozen pytest .github/scripts"""

import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from docs_headers import (
    Header,
    first_added,
    fix_dates,
    head_version,
    main,
    parse_header,
    validate,
)

OWNER = "[D](https://github.com/LilConsul)"
TABLE = "| Status | Created | Updated | Owner |\n|:--|:--|:--|:--|\n"


def page(
    status="Current",
    created="2026-11-30",
    updated="2026-12-13",
    owner=OWNER,
    body="Body",
):
    return f"# T\n\n{TABLE}| {status} | {created} | {updated} | {owner} |\n\n{body}\n"


OK = page()
TODAY = date(2026, 12, 14)


# ------------------------------------------------------------------ parse_header


def test_parse_ok():
    assert parse_header(OK) == Header("Current", "2026-11-30", "2026-12-13", OWNER, 4)


def test_parse_tolerates_spacing():
    text = f"# T\n\n{TABLE}|Current|2026-11-30 | 2026-12-13|{OWNER}\n\nBody\n"
    assert parse_header(text) == Header("Current", "2026-11-30", "2026-12-13", OWNER, 4)


def test_parse_missing_header_is_none():
    assert parse_header("# T\n\nBody\n") is None


def test_parse_old_columns_is_none():
    old = "# T\n\n| Status | Updated | Design by |\n|:--|:--|:--|\n| Current | 2026-12-13 | x |\n"
    assert parse_header(old) is None


# ------------------------------------------------------------------ validate


def test_validate_ok():
    assert validate("docs/info/a.md", OK) == []


def test_validate_superpowers_status():
    assert validate("docs/superpowers/specs/a.md", OK)
    assert validate("docs/superpowers/specs/a.md", page(status="Done")) == []


def test_validate_missing_header_shows_template():
    errors = validate("docs/info/a.md", "# T\n\nBody\n")
    assert len(errors) == 1
    assert "| Status | Created | Updated | Owner |" in errors[0]


def test_validate_bad_date():
    assert validate("docs/info/a.md", page(created="2026-13-01"))


def test_validate_created_after_updated():
    assert validate("docs/info/a.md", page(created="2026-12-14", updated="2026-12-13"))


def test_validate_owner_not_link():
    assert validate("docs/info/a.md", page(owner="Denys"))


# ------------------------------------------------------------------ fix_dates


def test_body_changed_sets_updated_today():
    fixed = fix_dates(page(body="New"), head_text=OK, first_added=None, today=TODAY)
    assert parse_header(fixed).updated == "2026-12-14"


def test_unchanged_keeps_updated():
    assert fix_dates(OK, head_text=OK, first_added=None, today=TODAY) == OK


def test_only_date_cells_changed_keeps_updated():
    head = page(updated="2026-12-01")
    assert fix_dates(OK, head_text=head, first_added=None, today=TODAY) == OK


def test_status_flip_sets_updated_today():
    fixed = fix_dates(
        page(status="Outdated"), head_text=OK, first_added=None, today=TODAY
    )
    assert parse_header(fixed).updated == "2026-12-14"


def test_created_filled_from_git_when_missing():
    fixed = fix_dates(
        page(created=""), head_text=OK, first_added=date(2026, 11, 1), today=TODAY
    )
    assert parse_header(fixed).created == "2026-11-01"


def test_created_never_rewritten():
    fixed = fix_dates(OK, head_text=OK, first_added=date(2026, 11, 1), today=TODAY)
    assert parse_header(fixed).created == "2026-11-30"


def test_new_file_gets_today():
    fixed = fix_dates(
        page(created="", updated=""), head_text=None, first_added=None, today=TODAY
    )
    header = parse_header(fixed)
    assert (header.created, header.updated) == ("2026-12-14", "2026-12-14")


def test_fix_writes_canonical_row():
    spaced = f"# T\n\n{TABLE}|Current|2026-11-30 | 2026-12-13|{OWNER}\n\nBody\n"
    assert fix_dates(spaced, head_text=spaced, first_added=None, today=TODAY) == OK


def test_fix_without_header_returns_text_unchanged():
    text = "# T\n\nBody\n"
    assert fix_dates(text, head_text=None, first_added=None, today=TODAY) == text


# ------------------------------------------------------------------ git helpers and main


def _git(*args, env=None):
    subprocess.run(["git", *args], check=True, capture_output=True, env=env)


def _commit(message, day):
    env = {
        **os.environ,
        "GIT_AUTHOR_DATE": f"{day}T12:00:00",
        "GIT_COMMITTER_DATE": f"{day}T12:00:00",
    }
    _git("commit", "-q", "-m", message, env=env)


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _git("init", "-q")
    _git("config", "user.name", "T")
    _git("config", "user.email", "t@example.com")
    _git("config", "core.autocrlf", "false")
    # Keep the developer's global git config (signing, hooks) out of the throwaway repo.
    _git("config", "commit.gpgsign", "false")
    _git("config", "core.hooksPath", ".no-hooks")
    (tmp_path / "docs" / "info").mkdir(parents=True)
    return tmp_path


def _write(path, text):
    Path(path).write_text(text, encoding="utf-8", newline="\n")


def test_first_added_follows_rename(git_repo):
    _write("docs/info/a.md", OK)
    _git("add", ".")
    _commit("add", "2026-11-01")
    _git("mv", "docs/info/a.md", "docs/info/b.md")
    _commit("rename", "2026-12-01")
    assert first_added("docs/info/b.md") == date(2026, 11, 1)


def test_first_added_new_file_is_none(git_repo):
    _write("docs/info/a.md", OK)
    assert first_added("docs/info/a.md") is None


def test_head_version_absent(git_repo):
    assert head_version("nope.md") is None


def test_main_hook_mode_unchanged_tree_is_noop(git_repo):
    _write("docs/info/a.md", OK)
    _git("add", ".")
    _commit("add", "2026-11-30")
    before = Path("docs/info/a.md").read_bytes()
    assert main(["docs/info/a.md"]) == 0
    assert Path("docs/info/a.md").read_bytes() == before


def test_main_hook_mode_fixes_and_fails(git_repo):
    _write("docs/info/a.md", OK)
    _git("add", ".")
    _commit("add", "2026-11-30")
    _write("docs/info/a.md", page(body="New"))
    assert main(["docs/info/a.md"]) == 1
    text = Path("docs/info/a.md").read_text(encoding="utf-8")
    assert parse_header(text).updated == date.today().isoformat()
    assert "\r" not in Path("docs/info/a.md").read_bytes().decode()


def test_main_hook_mode_skips_other_paths(git_repo):
    _write("README.md", "# R\n")
    assert main(["README.md"]) == 0


def test_main_check_reports_errors(git_repo):
    _write("docs/info/a.md", "# T\n\nBody\n")
    assert main(["--check"]) == 1
    assert Path("docs/info/a.md").read_text(encoding="utf-8") == "# T\n\nBody\n"


def test_main_check_ok(git_repo):
    _write("docs/info/a.md", OK)
    assert main(["--check"]) == 0


def test_migration_from_old_header_keeps_updated():
    old = "# T\n\n| Status | Updated | Design by |\n|:--|:--|:--|\n| Current | 2026-12-13 | x |\n\nOld\n"
    assert fix_dates(OK, head_text=old, first_added=None, today=TODAY) == OK


def test_main_hook_mode_staged_rename_keeps_dates(git_repo):
    _write("docs/info/a.md", OK)
    _git("add", ".")
    _commit("add", "2026-11-01")
    _git("mv", "docs/info/a.md", "docs/info/b.md")
    assert main(["docs/info/b.md"]) == 0
    assert Path("docs/info/b.md").read_text(encoding="utf-8") == OK


def test_main_hook_mode_staged_rename_fills_created_from_old_path(git_repo):
    _write("docs/info/a.md", page(created=""))
    _git("add", ".")
    _commit("add", "2026-11-01")
    _git("mv", "docs/info/a.md", "docs/info/b.md")
    main(["docs/info/b.md"])
    text = Path("docs/info/b.md").read_text(encoding="utf-8")
    assert parse_header(text).created == "2026-11-01"


def test_validate_empty_dates_say_how_to_fill_them():
    errors = validate("docs/info/a.md", page(created="", updated=""))
    assert any(
        "pre-commit run docs-headers --files docs/info/a.md" in e for e in errors
    )
