# CLI doctor redesign (design)

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-19 | 2026-12-19 | [Yevhen Karabanov](https://github.com/yehorkarabanov) |

## Why

`convertly doctor` output is currently plain unstyled text lines without the visual hierarchy and rounded panel styling used across the rest of the CLI (`--help`, `convertly formats`). It should match the modern `rich-click` theme while preserving exact text output for `--no-color` and machine-readable output for `--json`.

## Design

In `Mode.RICH` (TTY with color enabled), `convertly doctor` renders 4 rounded panels styled from `rich-click`'s theme:

1. **`Environment`**:
   - `Version`: convertly version
   - `Python`: version and executable path in parentheses
   - `Environment`: virtual environment path
   - `Source`: `editable from <path>` or `installed package`
2. **`Python packages`**:
   - Status symbol: `✓` in green for installed, `✗` in red for missing or version mismatch
   - Name, installed version (or `missing` / `installed X, wants Y`)
   - Optional extra annotation (`optional, convertly-core[extra]`) dimmed
   - If broken packages exist: warning line with reinstall command
3. **`Tab completion`**:
   - Shells (bash, zsh, fish, powershell) with installation status, completion script path, and profile hook file if configured
   - Completion cache file path and state (`exists` / `not created yet`)
4. **`Requirements`**:
   - Status symbol: `✓` in green for found, `✗` in red for missing
   - Requirement name and detected version
   - Converters that use this requirement (dimmed)
   - Source location for programs (`from the settings: ...`, `on PATH: ...`, `convertly install: ...`)
   - For missing requirements: reason and install command hint (`install: ...`)
5. **Summary footer**:
   - Displayed outside the panels:
   - Green `✓ All requirements found.` when healthy, or red `✗ N missing (pass --strict to fail on it).`

In `Mode.PLAIN` (`--no-color` or piped without TTY):
- Preserves the exact existing plaintext format with `ok` / `!!` and section headings.

In `Mode.JSON` (`--json`):
- Preserves the exact existing JSON dictionary structure (`ok`, `convertly`, `packages`, `completion`, `requirements`).

## Approaches

1. **4 panels with rich-click theme (picked)**: Matches the look and feel of `convertly --help` and `convertly formats`, grouping diagnostics into clear, scannable cards.
2. **Single large panel / table**: Merges environment info and tool requirements into one big table, which is harder to scan.
3. **Colored text without panels**: Keeps flat text output and only adds colored checkmarks, missing the signature rounded panel aesthetic.
