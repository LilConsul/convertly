# convertly install

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-19 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

Video conversions need [ffmpeg](https://ffmpeg.org), a separate program. `install` downloads one for
convertly, so you do not have to find a build and put it on PATH yourself.

```sh
convertly install ffmpeg
```

```text
ffmpeg 9.0.2 installed
```

You rarely have to type it: in a terminal, the first conversion that needs ffmpeg offers the download and
then goes on.

```text
PS> convertly "клип 1.mp4" -t webm
ffmpeg is needed for video and was not found on PATH.
? Download it now (39 MB, GPL build from PyPI)? (Y/n)
```

Nothing is downloaded without that yes or this command. With `--json`, `--quiet`, `--dry-run` or without a
terminal convertly never asks: the conversion fails with exit `5` and names the command.

Without a program, `install` shows what is there:

```text
PS> convertly install
ffmpeg  installed 9.0.2: C:\Users\me\AppData\Local\convertly\tools\ffmpeg\ffmpeg.exe
```

## Which ffmpeg convertly uses

The first one it finds:

1. the program `CONVERTLY_FFMPEG_PATH` names; if there is none at that path, it is an error;
2. `ffmpeg` on PATH, never one in the current folder;
3. the copy `convertly install` made.

So if you already have ffmpeg on PATH, you do not need this command. With `--force` it installs its own copy
anyway, but the one on PATH still comes first. [`convertly doctor`](doctor.md) shows which one is used.

## What is downloaded, and where it goes

- The build comes from PyPI, out of the [`imageio-ffmpeg`](https://pypi.org/project/imageio-ffmpeg/) package
  for your system (Windows, macOS and Linux). Only the program is taken from it; no Python package is
  installed.
- The release is fixed in convertly, and its size and SHA-256 are checked before anything runs. A download
  that does not match is thrown away, and an earlier copy stays as it was.
- The copy lives in the `tools` folder of convertly's data folder (`%LOCALAPPDATA%\convertly` on Windows).
  PATH, the registry and your Python environment are not changed.
- These builds of ffmpeg are under the GPL, not under convertly's own license. convertly only runs the
  program.

After an install or a removal, Tab completion and the [right-click menu](integrate.md) offer what can run now.

When there is no build for a system, the command says how to install ffmpeg by hand.

## Remove it

```sh
convertly install ffmpeg --remove
```

```text
ffmpeg removed
```

Do this before you uninstall convertly: uv, pipx and pip leave the copy behind.

## JSON

```sh
convertly install ffmpeg --json
```

```json
{"program": "ffmpeg", "version": "9.0.2", "path": "C:\\Users\\me\\AppData\\Local\\convertly\\tools\\ffmpeg\\ffmpeg.exe", "changed": false}
```

`changed` is false when there was nothing to do. `convertly install --json` prints
`{"programs": [{"program": ..., "version": ..., "path": ..., "origin": ...}]}`; `origin` is `setting`,
`path`, `managed` (convertly's own copy) or `null`.

## Exit codes

| Exit | Meaning                                                                      |
| ---- | ---------------------------------------------------------------------------- |
| 0    | installed, removed, or nothing to do                                         |
| 2    | usage: an unknown program, or `--force` and `--remove` together              |
| 5    | it could not be downloaded, checked, placed or removed; or no build for this system |
| 130  | interrupted                                                                  |

## All flags

From `convertly install --help`:

| Flag           | Value | Description                                           |
| -------------- | ----- | ----------------------------------------------------- |
| `--force`      |       | Install it even if it is on PATH or installed already. |
| `--remove`     |       | Delete the copy convertly installed.                  |
| `--json`       |       | Print the result as JSON on stdout.                   |
| `-h`, `--help` |       | Show this message and exit.                           |
