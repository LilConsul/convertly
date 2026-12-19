# CLI doctor redesign Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-19 | 2026-12-19 | [Yevhen Karabanov](https://github.com/yehorkarabanov) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Redesign `convertly doctor` output in `Mode.RICH` into 4 rounded panels styled from `rich-click`'s theme while keeping exact output for `--no-color` / `Mode.PLAIN` and `--json`.

**Architecture:** Create a dedicated renderer `convertly_cli.doctor.render` (analogous to `formats/render.py`) that builds Rich panels for Environment, Python Packages, Tab Completion, and Requirements using `rich-click` theme styles, and connects it to `doctor` command.

**Tech Stack:** Python 3.14, Click, Rich, rich-click, pytest.

**Spec:** [`docs/superpowers/specs/2026-12-19-cli-doctor-redesign-design.md`](docs/superpowers/specs/2026-12-19-cli-doctor-redesign-design.md)

## Global Constraints

- Output for `--json` is strictly unchanged.
- Output for `--no-color` / `Mode.PLAIN` is strictly unchanged to preserve script compatibility and existing assertions.
- Panels in `Mode.RICH` use rounded borders and styling from `RichHelpConfiguration` matching `convertly --help` and `convertly formats`.
- Exit codes for `--strict` (0 when healthy, 5 when broken or missing tools) remain unchanged.

## Review Focus

1. `Mode.RICH` output with all tools found shows green checkmarks and success summary.
2. `Mode.RICH` output with missing requirements or mismatched packages shows red crossmarks and install instructions.
3. `Mode.PLAIN` (`--no-color`) maintains exact plaintext strings (`ok` / `!!`).
4. `Mode.JSON` (`--json`) maintains exact dictionary keys and values.
5. Soft-wrap and console printing handles long paths without breaking URLs/paths into unintended linebreaks.

---

### Task 1: Doctor Rich Renderer

**Files:**
- Create: `src/backend/cli/convertly_cli/doctor/render.py`
- Test: `src/backend/cli/tests/doctor/test_render.py`

**Interfaces:**
- Consumes: `Finding`, `InstallReport` from `convertly_cli.doctor.command` (or shared models), `Mode` from `convertly_cli.common.output`.
- Produces: `render_doctor(findings: list[Finding], report: InstallReport, mode: Mode) -> RenderableType | list[str]` (or `RenderableType`).

- [ ] **Step 1: Write tests for `render_doctor` in RICH and PLAIN modes**

Create `src/backend/cli/tests/doctor/test_render.py` checking that in `Mode.RICH`, `render_doctor` returns a Rich `Group` containing 4 panels ("Environment", "Python packages", "Tab completion", "Requirements") and summary text, and in `Mode.PLAIN` it returns the exact expected lines.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest src/backend/cli/tests/doctor/test_render.py -v`
Expected: FAIL with ModuleNotFoundError or ImportError.

- [ ] **Step 3: Implement `render.py` with panel builders**

Implement `render.py` using `rich.panel.Panel`, `rich.table.Table`, `rich.text.Text`, `rich.console.Group`, and `RichHelpConfiguration` theme helpers (matching `formats/render.py`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest src/backend/cli/tests/doctor/test_render.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/backend/cli/convertly_cli/doctor/render.py src/backend/cli/tests/doctor/test_render.py
git commit -m "feat(cli): add rich panel rendering for doctor"
```

---

### Task 2: Connect Renderer to `doctor` Command & Update CLI Tests

**Files:**
- Modify: `src/backend/cli/convertly_cli/doctor/command.py`
- Modify: `src/backend/cli/tests/doctor/test_doctor.py`

**Interfaces:**
- Consumes: `render_doctor` from `convertly_cli.doctor.render`.
- Produces: `doctor` click command calling `render_doctor` and `show(...)`.

- [ ] **Step 1: Add RICH mode test in `test_doctor.py`**

Add tests in `test_doctor.py` validating that running `convertly doctor` without `--no-color` displays the panels ("Environment", "Python packages", "Tab completion", "Requirements") and colored indicators.

- [ ] **Step 2: Run test to verify failure / difference**

Run: `pytest src/backend/cli/tests/doctor/test_doctor.py -v`

- [ ] **Step 3: Update `doctor` command to use `render_doctor`**

Update `convertly_cli/doctor/command.py` to delegate rendering to `render_doctor(findings, report, mode)` and pass result to `show(...)`.

- [ ] **Step 4: Run all doctor tests to verify they pass**

Run: `pytest src/backend/cli/tests/doctor/ -v`
Expected: ALL PASS.

- [ ] **Step 5: Commit**

```bash
git add src/backend/cli/convertly_cli/doctor/command.py src/backend/cli/tests/doctor/test_doctor.py
git commit -m "feat(cli): update convertly doctor to use rich panels"
```

---

### Task 3: Full Backend Validation and Docs Check

**Files:**
- Docs: `docs/superpowers/specs/2026-12-19-cli-doctor-redesign-design.md`
- Docs: `docs/superpowers/plans/2026-12-19-cli-doctor-redesign.md`

- [ ] **Step 1: Run full test suite for CLI**

Run: `pytest src/backend/cli -v`
Expected: ALL PASS.

- [ ] **Step 2: Run backend linting and typecheck**

Run: `ruff check src/backend/cli` and `mypy -p convertly_cli` (or project equivalent via uv).

- [ ] **Step 3: Commit and update docs headers**
