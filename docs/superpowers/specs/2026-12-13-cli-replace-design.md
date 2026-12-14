# `--replace` for `convertly convert` (design)

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-13 | 2026-12-13 | [Denys Shevchenko](https://github.com/LilConsul) |

Issue #41, the last part kept in it (`watch` was dropped from the issue). Builds on the batch
design, [2026-12-10-cli-batch-design.md](2026-12-10-cli-batch-design.md).

## Intent

Convert files in place without piling up copies, with a safety net: the original goes to the
system trash, never deleted, so a result the user dislikes can be undone. Typical use: shrink a
folder of photos, `convertly "*.jpg" -t jpg -Q 70 --replace`, or switch format,
`convertly "*.png" -t jpg --replace`.

## Goals

- `--replace` on `convertly convert`, for one file and for batches.
- After an item's output is written, its original goes to the trash with `send2trash`.
- Same format is allowed with `--replace`: the result takes the original's name.
- The original is never deleted, and never trashed unless the output was written.

## Non-goals

- `convertly watch` (dropped from #41).
- Restoring from the trash: the system trash does it.
- Replacing originals across folders (`-o`) or under new names (`--name`).

## Anti-goals

- Losing a file: a failed conversion, a failed trash move or Ctrl+C must leave the original where
  it was.

## Approaches

1. **Trash in the CLI after each item (picked).** Core plans and converts as today; the CLI moves
   the original to the trash once the item's output is in place. Keeps core free of `send2trash`
   and of user-desktop concerns, matching where `keep_times` already runs.
2. Trash inside core's `convert()`. Rejected: core is shared by the worker and the API, which
   have no trash and must never touch inputs.
3. Rename the original to a backup (`a.png.bak`) instead of trashing. Rejected: the issue asks
   for the trash, and backups pile up next to the files.

## Behaviour

- **Different format** (`a.png -t jpg --replace`): convert as usual next to the input
  (`a.jpg`), then move `a.png` to the trash.
- **Same format** (`photo.jpg -t jpg -Q 70 --replace`): the output is written to a temporary name
  next to the original, the original goes to the trash, then the output is renamed to the
  original's name. A batch does not skip same-format files when `--replace` is given.
- **R10 still holds** for every other file: an output never replaces another input. The only
  file `--replace` takes the name of is the item's own original, after it is in the trash.
- **Flags:** `--replace` with `-o` or `--name` is a usage error (exit 2): in place means the same
  folder and the same name. With an existing output of a different format (`a.jpg` exists while
  converting `a.png`), `--overwrite`, `--skip-existing` and `--update` work as without
  `--replace`; a skipped item's original is not trashed.
- **Trash fails** (no trash on that drive, permission denied): the item fails with
  "converted, but could not move a.png to the trash: ..."; for a different format both files stay;
  for the same format the result stays under its temporary name, which the message names. Exit 4
  as for any failed item.
- **Ctrl+C:** an item whose original was not yet trashed keeps it; nothing half-done is trashed.
- **Output:** the summary adds `· N originals moved to trash`; `--dry-run` lines end with
  `(original to trash)`; JSON items get `"trashed": true|false`.
- **Exit codes:** unchanged.

## Constraints

- `send2trash` is a dependency of `cli` only, pinned with `==`.
- Plain output stays ASCII.

## Left to the builder

- Where in the runner the trash step lives (parent after `ItemFinished`'s output is known, like
  `keep_times`, is the expected place), and the temporary name for the same-format case (a
  hidden dot-file next to the original, so a crash never leaves it looking like an input).
- How the same-format plan item is represented in core's `BatchPlan` (e.g. a flag on the plan
  that disables the `same_format` skip and lets the output take the input's name).
