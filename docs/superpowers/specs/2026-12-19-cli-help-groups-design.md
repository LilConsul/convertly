# CLI help groups

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-19 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

## Why

`convertly photo.png -t jpg --help` should show at a glance which flags belong to this conversion and
which ones convertly always has. Today the converter's panel does not say what it is for, 21 other
flags share one `Options` panel, and without `-t` the converter's flags are missing with no reason given.

## Design

`convert` and `clip` show their flags in these panels, in this order:

| Panel | Flags |
| --- | --- |
| `Image options (only for PNG → JPG)` | the converter's own, titled with its label and the pair |
| `Output` | `--to`, `--output-dir`, `--name`, `--overwrite`, `--skip-existing`, `--update`, `--replace`, `--keep-times` |
| `Several files` | `--recursive`, `--jobs`, `--fail-fast` |
| `When done` | `--open`, `--reveal`, `--notify` |
| `General` | `--dry-run`, `--quiet`, `--verbose`, `--json`, `--log-file`, `--no-color`, `--help` |

- A panel with no flags is left out, so `clip` has no `Several files`.
- With a readable FILE and no target, a hint takes the place of the first panel:
  `PNG has more options, depending on the target. Add one to see them:`, then
  `convertly photo.png -t jpg --help` on its own line.
  `clip` shows the same hint for its PNG. The example is `jpg` when the file can become one, else the first target with options.
- Where the output encoding has no `→`, the title says `to`; a file name it cannot print becomes `FILE`.
- Non-goals: no flag is added, renamed or removed, and other commands keep their help.

## Approaches

1. **Groups by purpose** (picked): each list is short enough to scan.
2. Two panels, converter options and convertly options: simpler, but the second stays a list of 21 flags.
3. Panels called "Options" and "Flags": both are written with `--`, so the names would not tell them apart.
