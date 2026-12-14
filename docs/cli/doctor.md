# convertly doctor

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-14 | 2026-12-14 | [Denys Shevchenko](https://github.com/LilConsul) |

`doctor` answers "why can't I convert this?". It checks every Python module and program that the
converters need, shows the version it found and which converters use it, and for each missing one
prints the command that installs it for this operating system.

A missing tool only disables the converters that need it, so by default `doctor` exits 0 even when
something is missing. Pass `--strict` to make that an error, for example in a setup script.

```sh
convertly doctor
```

```text
ok Pillow 13.0.0  image, webp
!! ffmpeg  missing: ffmpeg not found on PATH (install: winget install ffmpeg)
  install: winget install ffmpeg
1 missing (pass --strict to fail on it).
```

In a terminal the markers are `✓` and `✗` and the output is coloured; piped, with `--no-color` or
with `NO_COLOR` set, it is plain text as above. The last line is `All requirements found.` when
nothing is missing.

## JSON

`convertly doctor --json` prints one object. `install` is present only when `found` is false;
`version` is `null` when unknown or missing.

```json
{
  "ok": false,
  "requirements": [
    {"name": "Pillow", "kind": "module", "found": true, "version": "13.0.0",
     "converters": ["image", "webp"]},
    {"name": "ffmpeg", "kind": "program", "found": false, "version": null,
     "converters": ["video"], "install": "winget install ffmpeg"}
  ]
}
```

`doctor` has no quiet mode.

## Exit codes

| Exit | Meaning                                                        |
| ---- | -------------------------------------------------------------- |
| 0    | the report was printed (a missing requirement too, without `--strict`) |
| 5    | `--strict` and at least one requirement is missing             |

## All flags

From `convertly doctor --help`:

| Flag           | Value | Description                                      |
| -------------- | ----- | ------------------------------------------------ |
| `--strict`     |       | Exit with status 5 when a requirement is missing. |
| `--json`       |       | Print the result as JSON on stdout.              |
| `--no-color`   |       | Print without colour or escapes.                 |
| `-h`, `--help` |       | Show this message and exit.                      |
