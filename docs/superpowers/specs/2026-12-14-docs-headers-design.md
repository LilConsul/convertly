# Docs page headers with dates from git

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-14 | 2026-12-14 | [Denys Shevchenko](https://github.com/LilConsul) |

## Why

A reader opening any page in `docs/` should see at a glance when it was written, when it last changed,
whether it still matches the code and whom to ask. Today only `info/`, `howto/` and `cli/` have a header
(`| Status | Updated | Design by |`), its date is typed by hand and nothing checks it; the 30 pages in
`superpowers/` have no common header at all.

## Goals

- One header on every page in `docs/info/`, `docs/howto/`, `docs/cli/`, `docs/superpowers/specs/` and
  `docs/superpowers/plans/`.
- `Created` and `Updated` are written by a tool, never by hand.
- CI fails on a missing or malformed header.

Non-goals: generating `Status` or `Owner` (git cannot know them); headers on `README.md`, `AGENTS.md` or
`docs/openapi.json`.

Anti-goal: a check that compares dates with git history. We squash-merge, so dates on `master` differ from
branch dates and such a check would fail on unrelated PRs.

## Approaches

1. **Pre-commit fixer hook** (picked). Fixes the header of staged pages the way ruff fixes code; CI runs
   it in check mode. Matches how the repo already works (fixer hooks, re-stage, CI safety net).
2. GitHub Action that commits the headers after each merge. Exact `master` dates, but a bot commit on the
   protected branch, a push token and a ruleset bypass.
3. CI check only. The author fixes dates by hand, the friction this removes.

## Design

The header, right after the `#` title and a blank line:

```
| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-11-30 | 2026-12-13 | [Denys Shevchenko](https://github.com/LilConsul) |
```

- **Status** (by hand). `info/`, `howto/`, `cli/`: `Draft`, `Planned`, `Current`, `Outdated`, as today.
  `superpowers/`: `Draft`, `Approved`, `Done`, `Superseded`.
- **Created** (tool). Written once when missing or not a date: the date git first added the file
  (`git log --follow --diff-filter=A`), or today for a new file. Never rewritten afterwards, so a squash
  merge does not move it.
- **Updated** (tool). Today, when the page differs from its `HEAD` version ignoring the two date cells;
  otherwise left as it is. So `pre-commit run --all-files` changes nothing, and a Status flip counts as an
  update.
- **Owner** (by hand), replaces `Design by`: a GitHub profile link, the person to ask and who keeps the
  page current.

The tool is a stdlib-only Python script, `.github/scripts/docs_headers.py`, run through
`uv run --project src/backend --frozen python` like the other local hooks.

- Hook mode (default, given file names): fixes the dates, exits 1 if it changed a file (re-stage, as with
  ruff). A page with no header, an unknown Status or no Owner link fails with a message that shows the
  header to add; the hook does not invent Status or Owner.
- `--check` (CI and `make check`): validates every page, writes nothing: header present, columns in order,
  known Status, valid dates, `Created` not after `Updated`, Owner is a link.

Wiring: a `[Repo] Docs headers` hook in `.pre-commit-config.yaml` scoped to the five folders; a
`[Shared] Docs headers` CI job gated on a new `docs` paths filter (plus the CI files and the script); a
`docs-check` Make target that `make check` runs; the rule in `AGENTS.md` (root) rewritten.

One-time backfill, in the same PR: rename `Design by` to `Owner` and add `Created` from git on the 14
existing pages; add the header to the 30 `superpowers/` pages (Owner from the first git author, Status
`Done`, or `Approved` where the work is not merged), and drop their `Date:` lines, which the header
replaces. Other preamble lines (`Issue:`, `Builds on:`) stay.

## Left to the builder

The parsing details, the error message wording, and how the backfill is run (a throwaway flag or a
one-off script that is not committed).

The new CI job name becomes a required status check only once someone adds it to the branch ruleset.
