# CLI Help Groups Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-19 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Group the flags in the help of `convert` and `clip`, and say which ones belong to the conversion.

**Architecture:** A new module `convert/help.py` owns the panels and the hint. `ConvertCommand` records the
format pair before parsing and draws its options through that module; `clip` inherits it.

**Tech Stack:** Python 3.14, rich-click 1.9 option panels.

**Spec:** [`2026-12-19-cli-help-groups-design.md`](../specs/2026-12-19-cli-help-groups-design.md)

## Global Constraints

- Panel names, order and hint wording exactly as in the spec.
- No flag is added, renamed or removed.

## Review Focus

- A file name with spaces or `[brackets]`: the hint quotes it and prints it as typed.
- An output encoding without `→` or the file name's letters: help still prints.
- `-t jpeg`: the title says `JPG`, the canonical name.
- A new flag nobody put in a group: a test fails, as it would fall into a stray `Options` panel.
- A format with no conversions, a missing file or a batch: no hint and no error.

### Task 1: Panels and hint

**Files:**
- Create: `src/backend/cli/convertly_cli/convert/help.py`
- Modify: `src/backend/cli/convertly_cli/convert/command.py`, `src/backend/cli/convertly_cli/clip/command.py`
- Test: `src/backend/cli/tests/test_help.py`

**Interfaces:**
- Produces: `option_panels()`, the four fixed panels, set on the command class;
  `write_options(command, ctx, formatter, *, cls, source, target, file)`, which draws the hint and the panels.

- [x] Write tests for the panel order and members, the titles, the hint and every Review Focus line; see them fail.
- [x] Implement `help.py` and use it from both commands; see the tests pass.

### Task 2: Documentation

**Files:** `docs/cli/convert.md`, `docs/cli/clip.md`, `docs/howto/extend-core.md`

- [x] Group the flag tables like the help, describe the panel title and the hint.
- [x] Run the backend checks and `make docs-check`, then commit.
