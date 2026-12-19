# Links and the clipboard as CLI inputs (design)

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-19 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

Issue #43, "Other inputs". The right-click menu and `--notify` shipped earlier
([design](2026-12-15-cli-right-click-design.md)).

## Why

A picture on a web page or in the clipboard had to be saved to a file before convertly could read it.
Both commands skip that step.

## Goals

- `convertly https://site.com/photo.jpg -t webp` downloads the file and writes `photo.webp` to the
  current folder, or to `-o DIR`.
- `convertly clip -t png` converts the copied image and puts the result back on the clipboard.

## Non-goals

- **`--remote`** and everything for **Linux** (the file-manager menu, `clip`): dropped from #43 by the owner.
- Several links in one command, and links in `info` or `compare`.

## Links

- Only `http` and `https`, also after a redirect. One link per command: together with another input or
  with `--replace` it is a usage error (exit 2). So is a link with a user name or password in it.
- Mistakes that need no file (an unknown option) are reported before anything is downloaded.
- A file over `max_input_size` is refused from its `Content-Length`; without one, the download stops at
  the limit. A download shorter than its `Content-Length` fails.
- Connecting and each read time out after 30 seconds. Every download problem exits 3.
- The name comes from `Content-Disposition`, else from the link after redirects, else it is `download`;
  always sanitized. An answer that is a web page says so instead of "unknown format".
- The file waits in a private temporary folder that goes away however the run ends, Ctrl+C included.
- `Last-Modified` becomes the file's time, so `--update` and `--keep-times` mean something.

## Clipboard

- The source is always a PNG of the copied image; options are those of the PNG converter for the target.
- **A PNG result goes back as an image** (the `PNG` format plus a bitmap on white for programs that
  know no transparency). **Any other result goes back as a copied file**: as an image it would be plain
  pixels again, and the compression would be lost.
- A copied file must outlive the command, so the last result stays in `clip/` in the cache folder. The
  next successful run deletes it.
- No image, an unreadable clipboard or a failed conversion leaves the clipboard as it was.
- On other systems: a usage error (exit 2).

## Approaches

| Part | Chosen | Why not the others |
|:--|:--|:--|
| Download | `urllib` from the standard library | `httpx` would be a new dependency for one GET request |
| Read the clipboard | Pillow `ImageGrab`, already installed | a script per system would do the same work |
| Write it | PowerShell and `osascript`, like the notifications | `pyperclip` handles only text; `ctypes` needs much more code |
