# convertly clip

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-19 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

`clip` converts the image you copied and puts the result back on the clipboard, so a screenshot never has
to be saved first. It works on Windows and macOS; on Linux it stops with exit `2`.

```sh
convertly clip -t jpg --quality 80
```

```text
clipboard.png -> clipboard.jpg  2.8 kB -> 1.6 kB (-43%)  0.0 s
The result is on the clipboard, as a file.
```

## What you can paste

| Target       | On the clipboard | Paste it into                                       |
| ------------ | ---------------- | --------------------------------------------------- |
| `png`        | an image         | a chat, a document, an image editor                 |
| anything else | a copied file   | a folder, a chat or a mail that accepts files       |

Only a PNG goes back as an image: pasted as an image, a JPEG or WebP would be plain pixels again and
lose its small size. A transparent PNG keeps its transparency; a program that reads only bitmaps gets it
on white.

A copied file must exist until you paste it, so convertly keeps the last result in the `clip` folder of its
cache (`%LOCALAPPDATA%\convertly` on Windows, `~/Library/Caches/convertly` on macOS). The next successful
`clip` deletes it. A [saved](#save-the-result-as-a-file) result is not kept there.

The clipboard is changed only once the conversion worked. `clip` converts an image, not a file copied in
Explorer or Finder; convert that one by its name:

```text
Error: the clipboard holds a copied file, not an image
Convert the file itself: convertly FILE -t FORMAT
```

## Save the result as a file

`--name` or `-o` saves the result too, next to putting it on the clipboard:

```sh
convertly clip -t webp --name screenshot    # screenshot.webp in the current folder
convertly clip -t webp -o shots             # shots/clipboard.webp
convertly clip -t webp --name screenshot -o shots --overwrite
```

A file that exists is kept unless you pass `--overwrite`. The extension is added to
a name without a dot.

`--open` shows the result in its default program. Without `--name` or `-o` that is the cached file, which the
next `clip` deletes.

## Flags

The options of the converter for the target work as they do in [`convert`](convert.md#converter-options);
`convertly clip -t jpg --help` lists them first, in their own panel. Without `-t`, a terminal asks for the target.

| Flag              | What it does                          |
| ----------------- | ------------------------------------- |
| `-t`, `--to`      | Target format, e.g. png.              |
| `-o`, `--output-dir PATH` | Also save the result in this folder. |
| `--name NAME`     | Also save the result, under this name, e.g. screenshot; in the current folder without -o. |
| `--overwrite`     | Replace an existing output file.      |
| `--open`          | Open the result when the conversion is done. |
| `-q`, `--quiet`   | Print nothing on success.             |
| `-v`, `--verbose` | Show how long each stage took.        |
| `--json`          | Print the result as JSON on stdout.   |
| `--log-file PATH` | Append a log to PATH.                 |
| `--no-color`      | Print without colour or escapes.      |
| `-h`, `--help`    | Show this message and exit.           |

## Exit codes

| Exit | When                                                                                |
| ---- | ----------------------------------------------------------------------------------- |
| 0    | converted, and the result is on the clipboard                                       |
| 1    | the result could not be put on the clipboard                                        |
| 2    | a bad format or option, or a system other than Windows and macOS                    |
| 3    | no image on the clipboard, it cannot be read or is too large, or the output exists                  |
| 5, 6 | a required tool is missing; the conversion failed, as in [`convert`](convert.md)    |
