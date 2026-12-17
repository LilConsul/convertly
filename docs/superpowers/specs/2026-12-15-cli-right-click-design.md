# Right-click conversion and `--notify` (design)

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-15 | 2026-12-17 | [Denys Shevchenko](https://github.com/LilConsul) |

Issue #43, part 1. The issue is separate pieces of work, done in this order with one branch and PR
each: right-click and `--notify` (this page), `--modern-menu` (Windows 11's new menu), `convertly clip`,
URL input, `--remote`.

Decisions marked *(call)* were made while writing this page; the rest was agreed beforehand.

## Intent

Convert a file from Explorer without opening a terminal: right-click a photo, pick PNG, get the PNG
next to it and a notification that says so. It is for people who would never type a command.

## Goals

- `convertly integrate install` adds "Convert with Convertly" to Explorer's right-click menu, with a
  submenu of targets, for the current user and without admin rights.
- Choosing a target converts every selected file in one run, with no window and one notification.
- `convertly integrate uninstall` removes every registry key it added.
- `convertly convert --notify` shows a desktop notification at the end, on Windows, macOS and Linux.

## Non-goals

- Windows 11's new right-click menu: the next PR. There the entry of this PR is under "Show more
  options" (Shift+F10). The new menu takes a native component in an app package, and admin rights once
  to register it, so it will be opt-in: `integrate install --modern-menu` explains why, asks through
  UAC, and keeps the registry entry if the user declines. That PR starts with a throwaway prototype,
  to learn whether an unsigned package is enough or a trusted certificate is needed.
- A Finder Quick Action or a Linux file-manager action: a later PR. On those systems `integrate`
  exits with a usage error saying that only Windows is supported for now.
- Folders in the menu, a progress window, an icon, and actions on the notification.

## Anti-goals

- Failing silently. With no window, an error nobody sees is worse than no feature.
- Overwriting or losing a file from a menu click.
- Leaving anything behind in the registry.
- A list of formats written into the CLI.

## Approaches

1. **A windowless command that gathers the files (picked).** Explorer starts one process per selected
   file. They hand their files to one of them, which runs one normal batch and shows one
   notification. Costs: the handover needs careful tests, and a conversion starts slightly later.
2. The plain CLI in a console window. The least code, but ten files mean ten windows and ten
   notifications, and the window must be held open or the error is lost.
3. One entry that opens its own picker window. Rejected: it drops the submenu the issue asks for and
   adds a step every time.

## The menu

```
Convert with Convertly  >  PNG
                           WebP
                           GIF
                           Other...
```

- It appears on files with an extension of any format that has a target available on this machine.
- The targets come from the registry at install time, with their labels, never the file's own format.
- The menu goes by extension, because Explorer does; the conversion goes by content. A PNG named
  `photo.jpg` becomes `photo.png` when it is converted alone, and is skipped as "already png" in a
  batch, as `convert` does today.
- At most eight targets are listed: those of the source's own category first, then by name *(call)*.
  "Other..." is always last. Today no format has more than five.
- `install` can be run again at any time. It rewrites the entries and removes those that no longer
  apply.

### Keeping it current

An installed menu follows the converters by itself: the next `convertly` run that loads them rewrites
the menu if its targets or labels changed, at the point where tab completion's catalog is refreshed
(`_refresh_completion_cache` in `app.py`).

- `install` writes a small record to the user's data folder: the Python environment that made the menu
  (`sys.prefix`) and the entries it wrote. `uninstall` deletes it.
- A run refreshes only if the record exists, names its own environment, and the menu is still in the
  registry. So an ordinary run never adds a menu, also not after `uninstall`, and `uv run convertly`
  from the repository never rewrites the global command's menu.
- The run compares the entries it would write with the record, not with whether the completion catalog
  just changed *(call)*: `completion install` also refreshes that catalog and would use up the change,
  a failed refresh would never be retried, and the catalog holds no labels.
- A refresh that fails is logged at debug level and never changes the command's output or exit code.
  The record is written last, so the next run tries again.

`install` itself builds the menu from the registry of converters and needs no completion cache. The
record and the comparison know nothing about Windows, so the macOS and Linux entries can reuse them.

### Registry

Everything is under `HKCU\Software\Classes`:

- `SystemFileAssociations\<.ext>\shell\Convertly`: `MUIVerb` (the title), `MultiSelectModel=Player`, an
  empty `SubCommands` value, and the submenu under a nested `shell` key. Python's installer uses the
  same form. The `ExtendedSubCommandsKey` subkey that Microsoft documents was tried on Windows 11 and
  does not work there: the entry shows, but a click ends in "no app associated".
- `AppUserModelId\Convertly`: the display name, so notifications come from "Convertly".

`SystemFileAssociations` adds to a file type without touching which program opens it. `Player` allows
100 selected files instead of 15; above that Windows hides the entry. It must be set on the entry and
on every target: without it on the entry, the submenu disappears at 16 files.

Each command is the full path of `convertlyw.exe` in the running environment, the target, and `"%1"`.

### `integrate uninstall`

It looks for our key under every extension in `SystemFileAssociations` rather than under today's
formats, so it also removes what an older version added. Then it removes parent keys that are left
with no values and no subkeys, and keeps any that hold something else. With nothing to remove it says
"Nothing to remove." and exits 0.

A running conversion holds its log or a lock open, and Windows then refuses to delete it. Once the menu and
the record are gone, such a file does not fail the command: it exits 0 and says in one line which file
stays. An error in the registry or the record still fails.

`make uninstall-cli` runs it before removing the CLI, as it does for tab completion. Both `integrate`
commands take `--json`, like `completion`.

## What a click does

`convertlyw` is a second entry point of the CLI package, declared as a GUI script so that Windows opens
no console.

1. **Hand over.** Each process writes its file's path to a spool folder for that target, in the user's
   cache folder, then tries to take that folder's lock. It does this before importing the app, so it
   is quick. A process that does not get the lock exits: its file is already handed over.
2. **Gather.** The lock's holder waits until no file has arrived for 0.5 s, at most 10 s in all
   *(call)*. It takes the files, releases the lock, then looks once more. If a file arrived in between
   it tries for the lock again, so no file is ever left behind.
3. **Convert.** It runs the normal `convert` command in the same process, with the files, `-t TARGET`
   and `--notify`, which says that it started and then how it ended (see Notifications). Detection,
   limits, name clashes and the batch rules are today's.

4. **Place for undo.** Explorer's Ctrl+Z covers only what the Windows shell did, and the conversion writes
   its files directly. So `convertlyw` passes the hidden `--undoable`, and once the run has converted,
   the new outputs of each folder move by rename into a hidden staging folder in that folder
   (`.convertly-undo-<8 hex>/files`, same volume), and one `Shell.Application` copy of its items into
   the folder (`CopyHere` with no progress UI, allow undo and no error UI: flags 4 + 64 + 1024, never
   "yes to all", which would let the shell replace a file) puts them back. Then the staging folder is
   deleted. One copy per folder is one Ctrl+Z per folder;
   a click has one folder in practice. Checked by hand on Windows 11: Ctrl+Z removes a copy made this way
   by another process.

Rules for placing:

- Only the files this run created move: never an input, never an output that existed before (the menu
  never passes `--overwrite` or `--replace`, and `--undoable` places nothing with them).
- One click at a time: `convertlyw` holds a per-user lock (`place.lock` in the clicks folder, released by
  the system if the process dies) from before converting until its files are placed, at most 10 minutes.
  So a later click checks for existing outputs only after the earlier one has put its files back, and
  `photo.jpg` and `photo.webp` clicked to PNG a second apart give one PNG and one "already exists", never
  one lost PNG. Terminal runs never take it. A lock that cannot be made (a cache folder that cannot be
  written) only means no waiting: the click converts anyway, and the check below still protects every file.
- Right before the copy, the script checks that no output's name is taken; if one is, it exits at once
  and the files are moved back (below), so the shell never replaces or asks about anything.
- The shell copies in the background, so its hidden PowerShell (no window, paths in its environment, never
  in the script) waits, bounded by 30 s plus 1 s per 10 MB (60 s plus 1 s per 2 MB on a network share),
  until every file has arrived whole: a shared open succeeds and the size and modification time match the
  staged file's (the copy may make a file full size first, and dates it only once it is done). A file that is whole
  and dated but locked by another program (a sync client, a virus scanner) counts after 2 s.
- An output is never lost. Every staged file whose copy did not arrive byte for byte (PowerShell could not
  start, timed out, or a file is missing) is moved back by rename. Our own copy stopped halfway (made since
  staging began, no larger than our file, and its bytes up to some point followed only by zeros) is removed
  first. If something else now has the name,
  the output is kept under the first free name (`photo (1).png`) and the end notice says so.
- A killed run (Task Manager, a crash, logging off, power loss) can leave files in its staging folder.
  Each staging folder holds a lock on its `owner` file while its run lives, which the system releases
  when the run dies. Before staging in a folder, a run puts back the files of every `.convertly-undo-*`
  folder there whose owner lock is free, the same way as above, and removes that folder; one whose run is
  still going is left alone. A staging folder a run could not remove is recovered the same way.
- The end notice is sent after placing, so what it names is final. The start notice is unchanged.
- Terminal runs (`convertly convert`, the "Other..." console) and other systems never place.

Rules:

- The operating system releases the lock when its holder dies. Spooled paths older than 60 s are
  dropped, so a crash never makes a later click convert old files.
- A file that arrives too late gets its own run and its own notification.
- An output that already exists is never overwritten. That file fails and the notification says why
  *(call)*.
- The working directory becomes the user's home folder once the files are gathered, before the app is
  imported and settings load: a home folder that cannot be reached gives one notification for the
  click, not one per file. Explorer may start the command in the clicked folder, and the engine reads
  `.env` and `convertly.toml` from the working directory: a file in Downloads must not configure
  Convertly.
- A GUI program has no `stdout` or `stderr`, so both are pointed at the null device first.
- `run_tool` starts programs without a window on Windows, or a future ffmpeg conversion would flash a
  console.

**Other...** gathers files the same way, then opens one console window running `convert` with those files
and no target: today's target picker. The window waits for Enter at the end, so the result can be read.

## Notifications

`--notify` on `convertly convert` shows one notification when the command ends, for one file or a
batch, after one saying that it started (below). It is off by default, and the right-click entry always passes it. It does not depend on how
long the run took *(call)*: whoever types the flag wants the notification.

| Outcome | Title | Text |
|:--|:--|:--|
| one file | Converted to PNG | photo.png |
| a batch | 10 files converted to PNG | the folder's name, or "in several folders" |
| some failed | 8 of 10 files converted to PNG | the first error, then "and 1 more" |
| all failed, or one file failed | Could not convert photo.jpg / 10 files | the first error |
| nothing to do | Nothing converted | the first reason, e.g. "photo.jpg: already png" |

- Skipped files are counted in the text ("2 skipped").
- The text holds file names only. An error's paths lose their folders, or the reason would be cut off.
- Every ending notifies, except Ctrl+C, `--dry-run` and a command line that does not parse.
- The output modes, `--json` included, and the exit codes do not change.
- No new dependency: Windows PowerShell's access to the toast API on Windows, `osascript` on macOS,
  `notify-send` on Linux. File names reach them as data (environment or arguments), never as part of a
  script's text.
- Without `integrate install`, Windows shows the notification as coming from PowerShell.
- A notification that cannot be shown is a warning and never changes the result. From the right-click
  entry there is nowhere to print a warning, so a failed conversion falls back to a plain message box.
- `convertlyw` catches anything unexpected and reports it the same way. It appends its log to a file in
  the user's cache folder, kept small.

**The start notice.** Added after trying the menu on Windows 11: a click showed nothing until the end.
As soon as the run knows what it converts (after planning, before the first conversion), `--notify` also
says that it started:

| Run | Title | Text |
|:--|:--|:--|
| one file | Converting photo.jpg to PNG | the folder's name |
| a batch | Converting 10 files to PNG | the folder's name, or "in several folders" |

- It counts only the files that will be converted, and the folder is where the results go.
- A run that ends before planning (a bad command line, a missing file, nothing to convert) sends none,
  only its end notice. Neither does `--dry-run`.
- The end notice is still exactly one per run; the start notice is extra.
- On Windows both toasts carry the same Tag, unique per run (process id, start time and a counter), and
  the Group `convertly`, so the end notice replaces the start in the notification centre and two clicks
  at once never replace each other's. macOS and Linux show two notices.
- The start's notifier is started without waiting for it, so it never slows the conversion. It never
  falls back to a message box, and its failure is only logged at debug level.
- Before the end notice is sent, the start's notifier is waited for (at most the notifier's usual
  timeout, then stopped), so the start can never replace the result.

## Where the code goes

- `cli/convertly_cli/integrate/`: `command.py`, the menu built from the catalog (pure data), the
  registry writer and remover, the record and refresh, and the windowless entry point with its gathering.
- `cli/convertly_cli/common/notify.py`: one function that shows a notification, per system.
- `convert` and its batch path: the flag, and what the notification says.
- `cli/convertly_cli/convert/undo.py`: placing the new files with the shell's copy (`--undoable`).
- Docs: a new `docs/cli/integrate.md`, the flag in `docs/cli/convert.md`, the index, the modules table in
  `src/backend/AGENTS.md`, and the `uninstall-cli` help text.

## Testing

CI runs on Linux only, so the logic must be testable there.

- The menu is plain data, tested against the registry of converters, including a fake format with more
  than eight targets.
- Install and uninstall run against an in-memory registry: a second install changes nothing, uninstall
  restores the exact starting state, and another program's keys survive.
- The same tests run against the real registry under a throwaway key, on Windows only.
- Gathering is tested with real processes: 20 at once give one run with 20 files, a crashed holder
  blocks nobody, stale paths are dropped, and a file that arrives while the lock is released is kept.
- Refresh: a new target updates an installed menu; nothing happens without a record, from another
  environment or after `uninstall`; a failure leaves the output and exit code alone and is retried.
- Notifications are tested by the command they would start, with file names holding quotes, `$`, `&`
  and non-ASCII letters.

By hand, on Windows 11, in this order:

1. Before the rest is built: confirm with a bare registry entry that a submenu with `Player` starts one
   process per file, for 1, 16 and 100 files. If not, use the default model with its limit of 15.
2. A JPEG converts to PNG next to the original, with one notification and no window.
3. Ten files give one notification; an existing output and a broken image give a readable error.
4. `uninstall` leaves no key behind.

These need the user's own terminal and Explorer: an app that virtualises the registry, such as the
Claude desktop app, writes to a private copy that Explorer does not see.

## Left to the builder

Names inside the modules, the lock and spool file formats, the exact wording of help and errors, and
the log's size limit.
