# convertly integrate

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-15 | 2026-12-15 | [Denys Shevchenko](https://github.com/LilConsul) |

`integrate` adds "Convert with Convertly" to the right-click menu of Windows Explorer. Right-click one
or more files, pick a format, and the results appear next to the originals, with one notification and
no window.

| Command                          | What it does                                                |
| -------------------------------- | ----------------------------------------------------------- |
| `convertly integrate install`    | adds the menu for your user, without admin rights           |
| `convertly integrate uninstall`  | removes the menu and every registry key and file it needed  |

It works on Windows only for now. On macOS and Linux both commands stop with exit `2`:

```text
Error: right-click integration supports only Windows for now
```

## Install

```sh
convertly integrate install
```

```text
Added "Convert with Convertly" for 9 file types.
On Windows 11 it is under "Show more options" (Shift+F10).
```

The menu starts `convertlyw.exe`, which `make install-cli` installs next to `convertly`. If it is missing,
for example because convertly was installed before this command existed, `install` says so and exits `5`:

```text
Error: C:\Users\you\AppData\Roaming\uv\tools\convertly-cli\Scripts\convertlyw.exe is missing
Run 'make install-cli' in the repository again, then 'convertly integrate install'.
```

Running `install` again is safe: it rewrites the menu. If convertly is installed in several Python
environments, the menu belongs to the one that ran `install` last.

`--json` prints the file extensions that got the menu and the program it starts:

```json
{"extensions": [".bmp", ".gif", ".jpe", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"], "command": "C:\\Users\\you\\AppData\\Roaming\\uv\\tools\\convertly-cli\\Scripts\\convertlyw.exe"}
```

## Where the menu is

- **Windows 10**: right-click a file. The entry is in the menu that opens.
- **Windows 11**: right-click a file, then choose "Show more options", or press Shift+F10 with the file
  selected. Windows 11 keeps entries like this one out of its new, short menu.

The submenu lists the formats the file can become on this computer, at most eight: those of the same
category first, then by name. It goes by the file's extension.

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
- One notification at the end says what was converted, or what went wrong. It is the one
  [`--notify`](convert.md) shows.
- **Other...** opens a console window that asks for the format, and waits for Enter at the end.
- **An existing file is never overwritten.** If `photo.png` is already there, converting `photo.jpg` to PNG
  fails, and the notification says why.
- **Up to 100 files** can be converted in one click. With more selected, Windows hides the entry: use
  `convertly FOLDER -r -t FORMAT` instead.
- The converter looks at a file's content, not at its name. A PNG that is called `photo.jpg` gets the menu of
  a JPEG, and converts as the PNG it is.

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

It removes the menu from every file type, also one that an older version or another Python environment added,
then the record, the files that clicks leave in convertly's cache folder (`clicks` and `right-click.log`), and
the folders that are then empty. Entries of other programs stay. `make uninstall-cli` runs it for you before
it removes convertly.

With nothing left to remove it prints `Nothing to remove.` With `--json` it lists the registry keys (below
`HKCU\Software\Classes`) and the files it removed:

```json
{"removed": []}
```

## Exit codes

| Exit | Meaning                                                                 |
| ---- | ----------------------------------------------------------------------- |
| 0    | done, also when there was nothing to remove                             |
| 2    | usage: not on Windows                                                   |
| 3    | the menu or a file could not be written or removed                      |
| 5    | `convertlyw.exe` is missing (`install` only)                            |

## All flags

From `convertly integrate install --help` and `uninstall --help`:

| Command     | Flag           | Description                         |
| ----------- | -------------- | ----------------------------------- |
| `install`   | `--json`       | Print the result as JSON on stdout. |
| `uninstall` | `--json`       | Print the result as JSON on stdout. |

Both take `-h`, `--help` too.
