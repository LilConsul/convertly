# convertly uninstall

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-19 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

`uninstall` deletes the ffmpeg that [`convertly install`](install.md) downloaded.

```sh
convertly uninstall ffmpeg
```

```text
ffmpeg uninstalled
```

An ffmpeg that you installed yourself, on PATH or at `CONVERTLY_FFMPEG_PATH`, is never touched, and convertly
goes on using it. Without any, the next video conversion offers the download again. When there is no copy, the
command prints `nothing to uninstall` and still exits `0`.

Run it before you uninstall convertly itself: uv, pipx and pip leave the copy behind.

## JSON

`convertly uninstall ffmpeg --json` prints one object; `changed` is false when there was nothing to delete:

```json
{"program": "ffmpeg", "version": null, "path": null, "changed": true}
```

## Exit codes

| Exit | Meaning                                                  |
| ---- | -------------------------------------------------------- |
| 0    | deleted, or nothing to delete                            |
| 2    | usage: no program, or an unknown one                     |
| 5    | it could not be deleted, such as while a conversion uses it |
| 130  | interrupted                                              |

## All flags

From `convertly uninstall --help`:

| Flag           | Value | Description                         |
| -------------- | ----- | ----------------------------------- |
| `--json`       |       | Print the result as JSON on stdout. |
| `-h`, `--help` |       | Show this message and exit.         |
