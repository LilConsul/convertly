# convertly uninstall

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-19 | 2026-12-21 | [Denys Shevchenko](https://github.com/LilConsul) |

`uninstall` deletes the copy of ffmpeg or Pandoc that [`convertly install`](install.md) downloaded.

```sh
convertly uninstall ffmpeg
```

```text
ffmpeg uninstalled
```

Use `convertly uninstall pandoc` to remove Pandoc. Copies installed separately stay in place.
When a conversion needs a missing program, Convertly offers the download again. When there is no copy, the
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
