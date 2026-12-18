# Right-click conversion on macOS (design)

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-17 | 2026-12-18 | [Denys Shevchenko](https://github.com/LilConsul) |

Issue #43, the right-click part, for macOS. The Windows menu (`convertly integrate install`) shipped in
#130 ([its design](2026-12-15-cli-right-click-design.md)). This page brings the same commands to
Finder.

## Why

On macOS today, `convertly integrate install` exits `2` with "supports only Windows". A Mac user
who wants to turn a few photos into PNG has to open a terminal. The goal is the Windows experience
in Finder: select files, pick a format, and the results appear next to the originals with one
notification. `uninstall` leaves nothing behind.

## Goals

- `convertly integrate install` adds **one Quick Action, "Convert with Convertly…"**, for the current
  user (`~/Library/Services`, no admin rights). `uninstall` removes it and every file it needed.
- A click on several files converts them **in one run**, with the start and end notices `--notify`
  already shows on macOS.
- The formats offered come from core's catalog **at click time**, so a new converter or a newly
  installed tool shows up with no reinstall.

## Non-goals

- **Linux.** Nobody can check it on a real desktop now. On Linux, `install` and `uninstall` keep
  exiting `2`, with the message changed to "right-click integration supports only Windows and macOS
  for now". Nautilus and Dolphin get their own issue.
- **Undo.** Finder's Cmd+Z cannot be fed from outside, so it does not remove the results (on Windows
  Ctrl+Z does). `--undoable` stays Windows-only.
- **A submenu per file type**, as on Windows. Quick Actions have no submenus. Only a Finder Sync
  extension could do that, and it needs a signed, compiled app.
- **Folders.** The action is offered for files. A folder is converted with `convertly FOLDER -r -t FMT`.

## Anti-goals

- **A permission prompt on every click.** A one-time macOS prompt with an Allow button is fine (the
  user agreed): "allow notifications" for Script Editor, which `--notify` already triggers from a
  terminal, and "access files in your Desktop/Documents/Downloads folder" the first time a result
  is written there. The docs name both. Not fine: a prompt that comes back on later clicks, or one
  that needs a trip to System Settings (Automation or Accessibility).
- A menu that ever converts with a **different convertly** than the one that ran `install`.
- Leftovers after `uninstall`: a bundle, a record, a log, or a stale Services entry.

## Approaches

1. **One Quick Action, then a list of formats (chosen).** One bundle. A click opens the native
   `choose from list` dialog with the formats the selection can become, then converts.
   The list is computed at click time, so the bundle rarely changes. It costs one extra step compared
   with Windows.
2. **One Quick Action per target format** ("Convert to PNG", …). One click, like Windows. But Finder
   filters Quick Actions only by Uniform Type Identifiers, which core does not have per format.
   The Quick Actions list would also grow with every converter, and the self-refresh would add and
   remove bundles. Rejected as heavier and harder to maintain.
3. **Finder Sync extension.** Real submenus, but it needs a signed, compiled app bundle. Rejected:
   far too heavy for a Python CLI.

The user picked 1.

## How it works

### What a click looks like

```text
right-click photo.jpg, a.jpg  >  Quick Actions  >  Convert with Convertly…

        ┌ Convertly ──────────────────────────┐
        │ Convert 2 files to:                  │
        │   PNG                                │
        │   WebP                               │
        │   GIF  …                             │
        │                     [Cancel] [Convert]│
        └──────────────────────────────────────┘
```

Then a notice "Converting 2 files to PNG", the conversion, and a notice with the result or the error,
as on Windows. Cancel ends the click with no notice.

### The Quick Action bundle

`install` writes `~/Library/Services/Convert with Convertly.workflow`, an Automator workflow bundle:

- `Contents/Info.plist`: an `NSServices` entry named "Convert with Convertly…", for files in Finder
  (`NSSendFileTypes` = `public.data`, which leaves folders out).
- `Contents/document.wflow`: one "Run Shell Script" action, input passed **as arguments**, whose
  script is only `exec "<absolute path to convertlyw>" --choose "$@"`. The path is quoted for the
  shell. The script has no other logic, so everything stays testable in Python.

Both files are generated as plists with `plistlib`. After writing or removing it, `install` and
`uninstall` run `/System/Library/CoreServices/pbs -update` so Finder sees the change without a logout.
If `pbs` fails, that is logged and ignored: the bundle is still right, and Finder picks it up later.

### `convertlyw --choose FILE...`

`convertlyw` (already installed as a script on macOS) gets a third form next to `TARGET FILE` and
`--pick FILE`:

1. The files are made absolute, then the working directory becomes the home folder, as on Windows.
   A Quick Action starts with a bare `PATH` (`/usr/bin:/bin:/usr/sbin:/sbin`), so `convertlyw` first
   appends the usual Homebrew and MacPorts folders that exist (`/opt/homebrew/bin`,
   `/usr/local/bin`, `/opt/local/bin`) and are not on it yet. Otherwise a tool such as ffmpeg that the
   terminal finds would be missing here, and the list would be shorter than `convertly formats`.
   *(My call: the bundle then holds no copy of the terminal's PATH, so it stays the same.)*
2. Each file's format is detected **by content**, the way `convert` does it, and the targets that can
   run here are looked up in the catalog. The list offers the targets **every** selected file has, in
   the menu's order (the source's category first, then by name, the same rule as `menu.py`), with
   their catalog labels. It is not cut to eight: it is a scrolling list.
3. If there is no common target, the click ends with one error notice that says so ("These files have
   no format in common: …"). If one file has no target at all, the notice names it.
4. The list is shown with `osascript` and `choose from list`. The labels reach it as **arguments**,
   never as script text, as `notify.py` already does. Cancel returns nothing, and the click ends quietly.
5. The chosen format runs the same `convert` as a Windows click (`-t FMT --notify --literal --quiet
   --log-file=…`) without `--undoable`, under the same placing lock.

No `gather` is needed: Finder passes every selected file to one run. Any failure ends in one
notification, as on Windows (`_report`). There is no message-box fallback on macOS: a notice that
cannot be shown is logged.

### `installed.py` and the `Integration` protocol

- `current()` returns a `MacMenu` on `darwin`, and still None elsewhere.
- `program()` looks for `convertlyw.exe` on Windows and `convertlyw` elsewhere. The `pip --user`
  scheme lookup stays as it is.
- `Values` stops being a Windows type: it becomes the integration's own JSON-able description of what
  it writes. For `MacMenu` that is the bundle's files, relative path → text. The record and
  `refresh` stay unchanged: they compare entries for equality. The bundle changes only when the
  program path or the bundle's shape changes, so refresh rarely writes on macOS.
- `MacMenu.entries()` is empty when no converter can run here (same rule as Windows: no menu with
  nothing in it). `remove()` deletes the bundle whichever environment wrote it. `present()` is "the
  bundle exists".
- A `Services` root (default `~/Library/Services`) and a `pbs` callable are injected, so tests run on
  Linux CI in a temporary folder.

### Install output

```text
Added "Convert with Convertly…" to Finder's Quick Actions.
Right-click files, then Quick Actions > Convert with Convertly…
```

`--json` prints `{"workflow": "<bundle path>", "command": "<convertlyw path>"}` on macOS. The Windows
keys stay as they are.

## Checking it

- **Tests (Linux CI):** the bundle's plists parse and hold the right keys and the quoted program path;
  write, rewrite and remove in a temporary Services folder; `present`; `pbs` failures ignored; the
  `--choose` flow with `osascript` and detection faked (common targets, no common target, cancel, one
  unknown file, labels passed as arguments); `program()` per platform; Linux still exits `2` with the
  new message.
- **Human check on the user's Mac**, before merge, recorded in the PR:
  1. `uv tool install` from the branch, then `convertly integrate install`.
  2. In Finder, right-click one JPEG, then three JPEGs: the action is under Quick Actions, the list
     shows, PNG converts, and exactly two notices appear (start, end). Any permission prompt appears
     on the first click only: a second click asks nothing.
  3. Cancel the list: nothing happens. Pick a format a file already has an output for: an error notice.
  4. A mixed selection with no common target: one error notice.
  5. `convertly integrate uninstall`: the action is gone from Finder (after relaunching Finder at
     most), and `~/Library/Services` and the data folder hold nothing of convertly's.

### Which macOS

The user's Mac runs the latest macOS; that is the one version a human checks, and the PR records it.
`install` does not refuse older versions (Python 3.14 already needs a recent macOS); the docs say
which version was checked. *(My call.)*

## Docs

`docs/cli/integrate.md` gets a macOS section (install, where the action is, what a click does, the
differences from Windows: a list instead of a submenu, no undo), and a screenshot from the Mac check.
The page says Linux is not supported yet. `src/backend/AGENTS.md` changes only if a convention does.

## Left to the builder

- The exact `document.wflow` keys. Copy what Automator itself writes for a "Run Shell Script" Quick
  Action with "Workflow receives current files in Finder", and keep a sample in the tests.
- Whether the dialog needs `activate` to come to the front, which the Mac check will show. It must not
  use `tell application "Finder"` or System Events, which would ask for Automation permission.
- Module layout (`integrate/macos.py` next to `windows.py`, the chooser in its own module or in
  `windowless.py`).
