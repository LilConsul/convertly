# convertly doctor

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-14 | 2026-12-21 | [Denys Shevchenko](https://github.com/LilConsul) |

`doctor` answers "why can't I convert this?" and "is convertly installed right?". It reports the
installation (version, Python, environment, and the checkout of an editable install), checks every
Python package convertly needs, shows where Tab completion is installed, and checks every Python
module and program that the converters need, with the version found and which converters use it.
For each missing requirement it prints the command that installs it for this operating system.

A missing tool only disables the converters that need it, so by default `doctor` exits 0 even when
something is missing. Pass `--strict` to make that an error, for example in a setup script. A
missing required package (or one whose version differs from its `==` pin) counts too; a missing
optional one, such as `numpy` without the `image` extra, does not.

```sh
convertly doctor
```

```text
Convertly
Version: 0.1.0
Python: 3.14.0 (/work/convertly/.venv/bin/python)
Environment: /work/convertly/.venv
Source: editable from /work/convertly/src/backend/cli

Python packages
ok click 8.5.1
!! questionary  missing
!! rich  installed 14.0.0, wants 15.0.0
ok pillow 13.0.0  optional, convertly-core[image]
2 package(s) to fix: make install-cli, or uv sync in src/backend.

Tab completion
bash: installed, script /home/me/.local/share/convertly/completion.bash, profile /home/me/.bashrc
zsh: not installed (convertly completion install)
fish: not installed (convertly completion install)
powershell: not installed (convertly completion install)
Cache: /home/me/.cache/convertly/completion-1-0a1b2c3d4e5f.json (exists)

Requirements
ok Pillow 13.0.0  image, webp
!! ffmpeg  missing: ffmpeg not found on PATH (install: convertly install ffmpeg)
  install: convertly install ffmpeg
1 missing (pass --strict to fail on it).
```

A program that was found shows its version, the converters that use it, and where it is: on PATH, set by
`CONVERTLY_FFMPEG_PATH`, or installed by [`convertly install`](install.md):

```text
ok ffmpeg 9.0.2-essentials_build-www.gyan.dev  animation, soundtrack, video  (convertly install: C:\Users\me\AppData\Local\convertly\tools\ffmpeg\ffmpeg.exe)
```

An installed package shows `Source: installed package`. Versions are judged only for `==` pins;
other specifiers (`>=2.2.0`) are not compared. In a terminal the markers are `✓` and `✗` and the
output is coloured; piped, with `--no-color` or with `NO_COLOR` set, it is plain text as above. The
last line is `All requirements found.` when no requirement is missing.

For Pandoc, the check requires version 3.1.6 or newer. Use [`convertly install pandoc`](install.md) if no compatible copy is available.

## When convertly cannot start

`convertly` imports its CLI libraries only after the Tab fast path. If one of them is missing from
the environment (an update added a dependency and the environment was not synced), every command,
`doctor` included, stops with a short message and exit status 5 instead of a traceback:

```text
convertly cannot start: the Python package 'questionary' is missing. Reinstall it: uv tool install --reinstall convertly-cli.
```

The command at the end, like every install hint for a Python package, fits how convertly was installed:
uv, pipx, pip, or `make install-cli, or uv sync in src/backend` for a clone.

## JSON

`convertly doctor --json` prints one object. `ok` is false when a requirement is missing, a
required package is missing, or a package differs from its pin. In `packages`, `problem` is
`"missing"`, `"mismatch"` or `null`. In `requirements`, `install` is present only when `found` is
false; `version` is `null` when unknown or missing; a program that was found also has its `path`
and `origin` (`setting`, `path` or `managed`).

```json
{
  "ok": false,
  "convertly": {"version": "0.1.0", "python": "3.14.0", "executable": "/work/convertly/.venv/bin/python",
                "environment": "/work/convertly/.venv", "editable_source": "/work/convertly/src/backend/cli"},
  "packages": [
    {"name": "click", "wanted": "==8.5.1", "installed": "8.5.1", "required_by": "convertly-cli",
     "optional_extra": null, "problem": null}
  ],
  "completion": {
    "shells": [
      {"shell": "bash", "installed": true, "script": "/home/me/.local/share/convertly/completion.bash",
       "script_exists": true, "hook_file": "/home/me/.bashrc"}
    ],
    "cache": "/home/me/.cache/convertly/completion-1-0a1b2c3d4e5f.json",
    "cache_exists": true
  },
  "requirements": [
    {"name": "Pillow", "kind": "module", "found": true, "version": "13.0.0",
     "converters": ["image", "webp"]},
    {"name": "ffmpeg", "kind": "program", "found": false, "version": null,
     "converters": ["animation", "soundtrack", "video"], "install": "convertly install ffmpeg"}
  ]
}
```

`doctor` has no quiet mode.

## Exit codes

| Exit | Meaning                                                        |
| ---- | -------------------------------------------------------------- |
| 0    | the report was printed (a missing requirement too, without `--strict`) |
| 5    | `--strict` and a requirement, a required package or a pinned version is wrong; also `convertly` itself when a CLI library is missing |

## All flags

From `convertly doctor --help`:

| Flag           | Value | Description                                      |
| -------------- | ----- | ------------------------------------------------ |
| `--strict`     |       | Exit with status 5 when a requirement or package is missing. |
| `--json`       |       | Print the result as JSON on stdout.              |
| `--no-color`   |       | Print without colour or escapes.                 |
| `-h`, `--help` |       | Show this message and exit.                      |
