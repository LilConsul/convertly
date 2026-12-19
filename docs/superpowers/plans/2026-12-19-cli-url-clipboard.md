# Links and the clipboard as CLI inputs (plan)

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-19 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

**Goal:** `convertly URL -t FORMAT` and `convertly clip -t FORMAT`.

**Spec:** [2026-12-19-cli-url-clipboard-design.md](../specs/2026-12-19-cli-url-clipboard-design.md)

**Constraints:** no new dependency; `core` stays untouched; PowerShell only in `ps1/` files, data through
the environment; no test uses the network beyond `127.0.0.1` or touches the real clipboard.

## Review focus

- A `?` in a link must not make it a glob, and `Path` must not rewrite `https://`.
- A server that sends no `Content-Length`, lies about it, or stops halfway.
- A hostile file name in `Content-Disposition` (`../../x`, a device name).
- A redirect to `file:` or `ftp:`.
- A failed conversion after the clipboard was read: the clipboard stays as it was.

## Task 1: links

- Create `convert/download.py`: `is_url(arg) -> bool`, `url_name(url) -> str`,
  `fetch(url, folder, *, limit, progress) -> Path` (raises `InvalidInputError`, `InputTooLargeError`).
- Modify `convert/command.py`: the pre-scan keeps links as typed (`URL_KEY`) and never makes them a batch;
  `convert` checks them, downloads into a temporary folder tied to the Click context, and goes on as for a file.
- Test `cli/tests/convert/test_download.py` against a local HTTP server.

## Task 2: `clip`

- Create `clip/clipboard.py`: `supported() -> bool`, `read_image(folder) -> Path` (raises `ClipboardError`),
  `write(path, *, as_image) -> None` (raises `ClipboardError`); `clip/ps1/copy.ps1`.
- Create `clip/command.py`: `clip`, with the converter's options, sharing `convert`'s steps (made public there).
- Register it in `app.py`. An autouse fixture in `cli/tests/conftest.py` refuses the real clipboard.
- Test `cli/tests/clip/`.

## Task 3: docs and checks

- `docs/cli/clip.md`, `convert.md`, `README.md`, `src/backend/AGENTS.md`.
- `make lint-be typecheck-be test-be docs-check`; both commands by hand on Windows.
