"""Keep the header of every docs page in shape, with its dates taken from git.

Every page in FOLDERS starts with its `#` title, a blank line, then:

    | Status | Created | Updated | Owner |
    |:--|:--|:--|:--|
    | Current | 2026-11-30 | 2026-12-13 | [Name](https://github.com/login) |

Status and Owner are written by hand. Created and Updated are written by this script:

- Created is filled only when it is missing or not a date: the day git first added the file
  (following renames), or today for a file git does not know yet. It is never rewritten, so a
  squash merge does not move it.
- Updated becomes today when the page differs from its HEAD version, ignoring the two date
  cells. An unchanged page keeps its date, so running the hook on every file changes nothing.

Hook mode (the pre-commit hook, given file names) fixes the dates and exits 1 if it changed a
file or a header is invalid. `--check` (CI, `make docs-check`) only validates, every page when
no file is given. Run by hand:

    uv run --project src/backend --frozen python .github/scripts/docs_headers.py --check
"""

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

FOLDERS = (
    "docs/info/",
    "docs/howto/",
    "docs/cli/",
    "docs/superpowers/specs/",
    "docs/superpowers/plans/",
)
COLUMNS = ("Status", "Created", "Updated", "Owner")
SEPARATOR = "|:--|:--|:--|:--|"
DOCS_STATUSES = frozenset({"Draft", "Planned", "Current", "Outdated"})
SUPERPOWERS_STATUSES = frozenset({"Draft", "Approved", "Done", "Superseded"})

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_OWNER = re.compile(r"\[[^\]]+\]\(https://github\.com/[A-Za-z0-9-]+\)")
_HEADER_LINE = 2  # title, blank line, then the column row
_VALUES_LINE = _HEADER_LINE + 2


@dataclass(frozen=True)
class Header:
    status: str
    created: str
    updated: str
    owner: str
    line: int  # index of the values row


def statuses_for(path: str) -> frozenset[str]:
    return (
        SUPERPOWERS_STATUSES
        if _posix(path).startswith("docs/superpowers/")
        else DOCS_STATUSES
    )


def template(path: str) -> str:
    statuses = "/".join(sorted(statuses_for(path)))
    return (
        f"| {' | '.join(COLUMNS)} |\n{SEPARATOR}\n"
        f"| <{statuses}> | | | [Your Name](https://github.com/<login>) |"
    )


def parse_header(text: str) -> Header | None:
    lines = text.split("\n")
    if len(lines) <= _VALUES_LINE or not lines[0].startswith("# ") or lines[1].strip():
        return None
    if tuple(_cells(lines[_HEADER_LINE])) != COLUMNS:
        return None
    values = _cells(lines[_VALUES_LINE])
    if len(values) != len(COLUMNS):
        return None
    return Header(*values, line=_VALUES_LINE)


def validate(path: str, text: str) -> list[str]:
    header = parse_header(text)
    if header is None:
        return [
            "missing header: after the `#` title and a blank line, add\n"
            + template(path)
            + "\n(the hook fills in Created and Updated)"
        ]
    errors = []
    if not header.created or not header.updated:
        errors.append(
            "Created and Updated are empty: commit through the hook, or run "
            f"`pre-commit run docs-headers --files {_posix(path)}`"
        )
    if header.status not in statuses_for(path):
        errors.append(
            f"Status {header.status!r} is not one of {', '.join(sorted(statuses_for(path)))}"
        )
    created, updated = _date(header.created), _date(header.updated)
    if created is None and header.created:
        errors.append(f"Created {header.created!r} is not a YYYY-MM-DD date")
    if updated is None and header.updated:
        errors.append(f"Updated {header.updated!r} is not a YYYY-MM-DD date")
    if created and updated and created > updated:
        errors.append(f"Created {header.created} is after Updated {header.updated}")
    if not _OWNER.fullmatch(header.owner):
        errors.append(f"Owner {header.owner!r} is not a link to a GitHub profile")
    return errors


def fix_dates(
    text: str, *, head_text: str | None, first_added: date | None, today: date
) -> str:
    header = parse_header(text)
    if header is None:
        return text
    created = header.created
    if _date(created) is None:
        created = (first_added or today).isoformat()
    updated = header.updated
    if head_text is None:
        updated = today.isoformat()
    elif parse_header(head_text) is None:
        # HEAD has no header in this format yet (the page is being migrated): keep a valid date.
        if _date(updated) is None:
            updated = today.isoformat()
    elif _without_dates(text) != _without_dates(head_text) or _date(updated) is None:
        updated = today.isoformat()
    return _with_row(text, header, created, updated)


def head_version(path: str) -> str | None:
    result = subprocess.run(
        ["git", "show", f"HEAD:{_posix(path)}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    return result.stdout if result.returncode == 0 else None


def first_added(path: str) -> date | None:
    result = subprocess.run(
        [
            "git",
            "log",
            "--follow",
            "--diff-filter=A",
            "--format=%as",
            "--",
            _posix(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    days = result.stdout.split()
    return date.fromisoformat(days[-1]) if result.returncode == 0 and days else None


def staged_renames() -> dict[str, str]:
    """New path -> old path for every rename staged in the index."""
    result = subprocess.run(
        ["git", "diff", "--cached", "-M", "--name-status", "--diff-filter=R"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    renames = {}
    for line in result.stdout.splitlines():
        _, old, new = line.split("\t")
        renames[_posix(new)] = _posix(old)
    return renames


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="*", help="pages to fix (hook mode) or check")
    parser.add_argument(
        "--check", action="store_true", help="validate only, write nothing"
    )
    args = parser.parse_args(argv)

    if args.check:
        paths = [_posix(f) for f in args.files] or _all_pages()
    else:
        paths = [_posix(f) for f in args.files if _in_scope(f)]

    # A staged rename has no history under its new name yet: read HEAD and git log at the old one.
    renames = {} if args.check else staged_renames()
    failed = False
    for path in paths:
        text = Path(path).read_text(encoding="utf-8")
        if not args.check:
            source = renames.get(path, path)
            fixed = fix_dates(
                text,
                head_text=head_version(source),
                first_added=first_added(source),
                today=date.today(),
            )
            if fixed != text:
                Path(path).write_text(fixed, encoding="utf-8", newline="\n")
                print(f"docs_headers: updated {path}")
                failed = True
                text = fixed
        for error in validate(path, text):
            print(f"docs_headers: {path}: {error}")
            failed = True
    return 1 if failed else 0


def _posix(path: str) -> str:
    return path.replace("\\", "/").removeprefix("./")


def _in_scope(path: str) -> bool:
    path = _posix(path)
    return path.endswith(".md") and path.startswith(FOLDERS)


def _all_pages() -> list[str]:
    return sorted(p.as_posix() for folder in FOLDERS for p in Path(folder).glob("*.md"))


def _cells(line: str) -> list[str]:
    line = line.strip()
    if not line.startswith("|"):
        return []
    return [cell.strip() for cell in line.strip("|").split("|")]


def _date(value: str) -> date | None:
    if not _DATE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _with_row(text: str, header: Header, created: str, updated: str) -> str:
    lines = text.split("\n")
    lines[header.line] = f"| {header.status} | {created} | {updated} | {header.owner} |"
    return "\n".join(lines)


def _without_dates(text: str) -> str:
    header = parse_header(text)
    return text if header is None else _with_row(text, header, "", "")


if __name__ == "__main__":
    sys.exit(main())
