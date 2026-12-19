# convertly integrate

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-15 | 2026-12-18 | [Denys Shevchenko](https://github.com/LilConsul) |

`integrate` adds "Convert with Convertly" to the right-click menu of Windows Explorer or macOS Finder.
Right-click one or more files, pick a format, and the results appear next to the originals, with a
notification and no window.

| Command                          | What it does                                                |
| -------------------------------- | ----------------------------------------------------------- |
| `convertly integrate install`    | adds the menu for your user, without admin rights           |
| `convertly integrate uninstall`  | removes the menu and every registry key and file it needed  |

It works on Windows and macOS. On Linux both commands stop with exit `2`:

```text
Error: right-click integration supports only Windows and macOS for now
```

## Install

```sh
uv tool install convertly-cli     # once, if convertly is not installed yet
convertly integrate install
```

pipx and pip work too: see [Install](README.md#install). `uvx` is not enough: it runs convertly from a
temporary environment, and the menu needs a program that stays where it is.

```text
Added "Convert with Convertly" for 9 file types.
On Windows 11 it is under "Show more options" (Shift+F10).
```

The menu starts `convertlyw.exe`, which is installed together with `convertly`. If it is missing, `install`
says how to repair the installation, for the installer you used, and exits `5`:

```text
Error: C:\Users\you\AppData\Roaming\uv\tools\convertly-cli\Scripts\convertlyw.exe is missing
Reinstall convertly: uv tool install --reinstall convertly-cli. Then run 'convertly integrate install'.
```

Running `install` again is safe: it rewrites the menu. If convertly is installed in several Python
environments, the menu belongs to the one that ran `install` last.

`--json` prints the file extensions that got the menu and the program it starts:

```json
{"extensions": [".bmp", ".gif", ".jpe", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"], "command": "C:\\Users\\you\\AppData\\Roaming\\uv\\tools\\convertly-cli\\Scripts\\convertlyw.exe"}
```

## macOS

On macOS, `convertly integrate install` writes one Finder Quick Action for the current user:

```text
Added "Convert with Convertly…" to Finder's Quick Actions.
Right-click files, then Quick Actions > Convert with Convertly…
If it is not listed, turn it on in Quick Actions > Customize…
If it shows a blank icon, relaunch Finder: Option-right-click Finder in the Dock > Relaunch
```

The action is at `~/Library/Services/Convert with Convertly.workflow`. It is also available from the
Services menu. Right-click files (folders are not offered), choose **Quick Actions**, and choose
**Convert with Convertly…**. macOS may leave a new Quick Action off: if it is only under **Services**,
choose **Quick Actions > Customize…** and tick it (the same list is in System Settings > General >
Login Items & Extensions > Finder). The action shows the convertly mark, which macOS tints for light and
dark menus. Finder reads the images of a Quick Action once per launch, so after an install or an update
that changes the icon it shows a blank document until Finder is relaunched (Option-right-click Finder in
the Dock, then **Relaunch**). A native list asks for the format shared by every selected file:

```text
Convert 2 files to:
  PNG
  WebP
  GIF
```

One run converts every selected file with its default options and uses the usual start and end
notifications. Cancel does nothing. Unlike Windows, macOS does not offer a submenu per file type, an
"Other..." item, or undo with Cmd+Z. macOS may ask once for notification, Desktop, Documents or
Downloads access.

Checked on macOS `<version>`.

`--json` reports the workflow bundle and the windowless program it starts:

```json
{"workflow": "/Users/you/Library/Services/Convert with Convertly.workflow", "command": "/Users/you/.local/bin/convertlyw"}
```

`convertly integrate uninstall` removes the whole workflow bundle and its record. It also removes the
log and click files Convertly uses.

## Where the menu is

- **Windows 10**: right-click a file. The entry is in the menu that opens.
- **Windows 11**: right-click a file, then choose "Show more options", or press Shift+F10 with the file
  selected. Windows 11 keeps entries like this one out of its new, short menu.

![The Convert with Convertly submenu in Explorer](img/integrate-menu.png)

The entry shows the convertly icon. The submenu lists the formats the file can become on this computer,
at most eight: those of the same category first, then by name. It goes by the file's extension.

```text
Convert with Convertly  >  BMP
                           GIF
                           PNG
                           TIFF
                           WebP
                           Other...
```

### Bring back the classic menu on Windows 11

You can make Windows 11 always open the classic menu, with every entry in it. This changes the menu for
**every program's entries**, not only convertly's, and only for your user. Convertly never does it for you.

```powershell
reg add "HKCU\Software\Classes\CLSID\{86ca1aa0-34aa-4e8b-a509-50c905bae2a2}\InprocServer32" /ve /f
```

This creates the key with an empty default value. Sign out and in again, or restart Windows Explorer from
Task Manager. To get the new menu back, delete the key and restart Explorer again:

```powershell
reg delete "HKCU\Software\Classes\CLSID\{86ca1aa0-34aa-4e8b-a509-50c905bae2a2}" /f
```

## What a click does

- Choosing a format runs [`convertly convert`](convert.md) on every selected file in one run, with the
  converter's default options. The results are written next to the originals, which stay as they are.
- A notification says the conversion started ("Converting 3 files to PNG"), and when it ends, a second
  one says what was converted, or what went wrong. These are the ones [`--notify`](convert.md) shows. On
  Windows the second replaces the first, so the notification centre keeps one per click.
- **Ctrl+Z in Explorer removes the files of the last click.** Convertly puts the new files in place with a
  copy of the Windows shell, the way Explorer copies files, so Explorer's undo knows them: press Ctrl+Z in
  the folder and they go to the Recycle Bin. Only the files the click created are removed; the originals
  and every file that was there before stay. A click whose results are in several folders needs one Ctrl+Z
  per folder. If something took a result's name while it was being put in place, the result is kept under
  a free name such as `photo (1).png`, and the notification names it. If the shell copy cannot run, the
  results stay all the same; only Ctrl+Z does not remove them. A conversion typed in a terminal is not undone
  this way. Clicks run one after the other, so two clicks that make the same file never overwrite each
  other: the later one says the file already exists. If a click is stopped halfway (a crash, logging off),
  the next click in that folder puts its files back.
- **Other...** opens a console window that asks for the format, and waits for Enter at the end.
- **An existing file is never overwritten.** If `photo.png` is already there, converting `photo.jpg` to PNG
  fails, and the notification says why.
- **Up to 100 files** can be converted in one click. With more selected, Windows hides the entry: use
  `convertly FOLDER -r -t FORMAT` instead.
- The converter looks at a file's content, not at its name. A PNG that is called `photo.jpg` gets the menu of
  a JPEG, and converts as the PNG it is.

![The notification while a click converts](img/integrate-notice-start.png)

## It stays current by itself

When a new version of convertly can convert more, or a tool that a converter needs is installed, the menu
follows: the next run that uses the converters (such as `convert`, `formats`, or a click in the menu)
rewrites it. Only the installation that added the menu does this, and only while the menu is there, so a run
never brings back a menu you removed. A failed update never changes the output or the exit code of that run;
the next one tries again.

To know what it wrote, `install` keeps a small record, `right-click.json`, in `%APPDATA%\convertly`.

## Uninstall

```sh
convertly integrate uninstall
```

```text
Removed "Convert with Convertly".
```

**Run it before you uninstall convertly.** uv, pipx and pip remove only the program: the menu would stay, and
its entries would start a program that is gone.

It removes the menu from every file type, also one that an older version or another Python environment added,
then the record, the files that clicks leave in convertly's cache folder (`clicks` and `right-click.log`), and
the folders that are then empty. Entries of other programs stay. In a clone, `make uninstall-cli` runs it for
you before it removes convertly.

While a conversion is running, Windows does not let its log be deleted. The menu is removed all the same, and
a line on stderr (not with `--json`) names the file that stays. You can delete it later:

```text
Removed "Convert with Convertly".
C:\Users\you\AppData\Local\convertly\right-click.log stays: a conversion is using it.
```

With nothing left to remove it prints `Nothing to remove.` With `--json` it lists the registry keys (below
`HKCU\Software\Classes`) and the files it removed:

```json
{"removed": []}
```

## Exit codes

| Exit | Meaning                                                                  |
| ---- | ------------------------------------------------------------------------ |
| 0    | done, also when there was nothing to remove, or a log in use stays       |
| 2    | usage: not on Windows                                                    |
| 3    | the menu or its record could not be written or removed                   |
| 5    | `install` only: `convertlyw.exe` is missing, or no converter can run     |

## All flags

From `convertly integrate install --help` and `uninstall --help`:

| Command     | Flag           | Description                         |
| ----------- | -------------- | ----------------------------------- |
| `install`   | `--json`       | Print the result as JSON on stdout. |
| `uninstall` | `--json`       | Print the result as JSON on stdout. |

Both take `-h`, `--help` too.
