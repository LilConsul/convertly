# convertly formats

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-13 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

`formats` answers "what can this become?". With no arguments it lists every conversion this
machine can run. With a QUERY it looks one thing up: a file, a format, an extension, a MIME type,
a category or a converter.

The list comes from the converters installed with convertly and the tools on this machine, so it
can differ between computers. The examples below were run in the demo folder described in the
[CLI overview](README.md#the-examples).

![convertly formats image](img/formats.gif)

## List every conversion

```sh
convertly formats
```

```text
╭─ Image ──────────────────────────────────────────────────────────────────────────────────────────╮
│ bmp   →  gif jpg pdf png tiff webp                                                               │
│ gif   →  bmp jpg pdf png tiff webp                                                               │
│ jp2   →  bmp gif jpg pdf png tiff webp                                                           │
│ jpg   →  bmp gif pdf png tiff webp                                                               │
│ png   →  bmp gif jpg pdf tiff webp                                                               │
│ tiff  →  bmp gif jpg pdf png webp                                                                │
│ webp  →  bmp gif jpg pdf png tiff                                                                │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
╭─ Document ───────────────────────────────────────────────────────────────────────────────────────╮
│ pdf  →  jpg png tiff webp                                                                        │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
bmp, gif, jpg, png, tiff, webp and pdf can also be re-encoded to themselves (same format, new
options).
```

Each panel is a category. The left column is the source format, the right one what it can become.
`jp2` can be read but not written, so it has a row but never shows up as a target.

## Look one thing up

QUERY can be any of these:

| QUERY           | Example                       | Shows                                                  |
| --------------- | ----------------------------- | ------------------------------------------------------ |
| a file          | `convertly formats photo.png` | its detected format and what it can become            |
| a format        | `convertly formats jpeg`      | that format; aliases such as `jpeg` work               |
| an extension    | `convertly formats .tif`      | the format behind it                                   |
| a MIME type     | `convertly formats image/png` | the format behind it                                   |
| a category      | `convertly formats image`     | every format in it                                     |
| a converter     | `convertly formats image`     | the converter's options                                |

A file is recognised from its content, not only its name:

```sh
convertly formats photo.png
```

```text
photo.png: png (image)
╭─ Image ──────────────────────────────────────────────────────────────────────────────────────────╮
│ png  →  bmp gif jpg pdf tiff webp                                                                │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
png can also be re-encoded to itself (same format, new options).
These convert to png: bmp gif jp2 jpg tiff webp pdf
```

An extension or MIME type says which format it is first:

```sh
convertly formats .tif
```

```text
.tif is tiff (image)
╭─ Image ──────────────────────────────────────────────────────────────────────────────────────────╮
│ tiff  →  bmp gif jpg pdf png webp                                                                │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
tiff can also be re-encoded to itself (same format, new options).
These convert to tiff: bmp gif jp2 jpg png webp pdf
```

A known format with nothing to convert it to says so, and still exits `0`:

```text
PS> convertly formats notes.txt
notes.txt: txt (text)
No conversions from txt yet.

PS> convertly formats video
No conversions from video files yet.

PS> convertly formats archive.zip
archive.zip: zip (archive)
No conversions from zip yet.
```

## See a converter's options

When QUERY names a converter, its options follow the table: the flags you can add to
`convertly convert`. Here `image` is both the category and the converter's name:

```sh
convertly formats image
```

```text
╭─ Image ──────────────────────────────────────────────────────────────────────────────────────────╮
│ bmp   →  gif jpg pdf png tiff webp                                                               │
...
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
bmp, gif, jpg, png, tiff and webp can also be re-encoded to themselves (same format, new options).
╭─ Image options ──────────────────────────────────────────────────────────────────────────────────╮
│ --resize                              TEXT                       Fit within WIDTHxHEIGHT,        │
│                                                                  keeping aspect ratio. Never     │
│                                                                  upscales.                       │
│ --strip-metadata/--no-strip-metadata                             Remove EXIF (camera, GPS),      │
│                                                                  comments and other metadata.    │
│                                                                  The colour profile is kept.     │
│                                                                  [default: on]                   │
│ --quality                             INTEGER RANGE [1<=x<=100]  JPEG quality. Only for jpg      │
│                                                                  output.                         │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
╭─ Image to PDF options ───────────────────────────────────────────────────────────────────────────╮
│ --strip-metadata/--no-strip-metadata                       Remove EXIF (camera, GPS), comments   │
│                                                            and other metadata. The colour        │
│                                                            profile is kept. [default: on]        │
│ --page-size                           [fit|a4|letter]      Fit the page to the image or center   │
│                                                            it proportionally on A4 or Letter.    │
│                                                            [default: fit]                        │
│ --margin                              NUMBER RANGE [x>=0]  Minimum margin on each side in PDF    │
│                                                            points (72 points per inch).          │
│                                                            [default: 0]                          │
╰──────────────────────────────────────────────────────────────────────────────────────────────────╯
...
```

A category also brings the options of every other converter that reads it, here
`Image to PDF options` and `WebP options`. `--converter NAME` shows one converter alone: its rows
and its options.

## Filter with flags

The flags narrow the list instead of looking one thing up. They combine with each other:

```sh
convertly formats --from webp           # only what webp can become
convertly formats --to gif              # only sources that can become gif
convertly formats --group image         # only one category
convertly formats --converter image     # one converter, with its options
```

`--all` adds the tools that are missing and how to install them. On a machine with everything
installed:

```sh
convertly formats --all
```

```text
...
bmp, gif, jpg, png, tiff, webp and pdf can also be re-encoded to themselves (same format, new
options).
Missing tools: none, every conversion can run here.
```

## Output modes

In a terminal, `formats` draws the rounded panels above. When stdout is not a terminal, or with
`--no-color` or `NO_COLOR` set, it prints a borderless table instead:

```sh
convertly formats --no-color
```

```text
From  To                             Group
bmp   gif jpg pdf png tiff webp      image
gif   bmp jpg pdf png tiff webp      image
jp2   bmp gif jpg pdf png tiff webp  image
jpg   bmp gif pdf png tiff webp      image
png   bmp gif jpg pdf tiff webp      image
tiff  bmp gif jpg pdf png webp       image
webp  bmp gif jpg pdf png tiff       image
pdf   jpg png tiff webp              document
bmp, gif, jpg, png, tiff, webp and pdf can also be re-encoded to themselves (same format, new
options).
```

`--json` prints one object for scripts. It is the same shape the API returns from its formats
endpoint: `categories` with every category, `formats` with each source and its targets, and
`converters` with their options when a converter was asked for. Every entry has a `label` to show
people; the keys (`format`, `name`, a choice's `value`) are what you type.

```sh
convertly formats --from webp --json
```

```json
{"query": null, "categories": [{"name": "image", "label": "Image"}, {"name": "audio", "label": "Audio"}, {"name": "video", "label": "Video"}, {"name": "document", "label": "Document"}, {"name": "archive", "label": "Archive"}, {"name": "text", "label": "Text"}], "formats": [{"format": "webp", "label": "WebP", "category": "image", "aliases": [], "extensions": [".webp"], "mime": "image/webp", "targets": [{"format": "bmp", "label": "BMP", "converter": "image", "available": true, "reason": null}, {"format": "gif", "label": "GIF", "converter": "image", "available": true, "reason": null}, {"format": "jpg", "label": "JPEG", "converter": "image", "available": true, "reason": null}, {"format": "pdf", "label": "PDF", "converter": "image_to_pdf", "available": true, "reason": null}, {"format": "png", "label": "PNG", "converter": "image", "available": true, "reason": null}, {"format": "tiff", "label": "TIFF", "converter": "image", "available": true, "reason": null}, {"format": "webp", "label": "WebP", "converter": "webp", "available": true, "reason": null}]}], "converters": []}
```

`formats` has no quiet mode.

## Exit codes

| Exit | Meaning                                              |
| ---- | ---------------------------------------------------- |
| 0    | the list or the answer was printed                   |
| 2    | usage: a QUERY or format convertly does not know (`Error: no format, category or converter named 'nonsense'.`), an unknown flag, or a flag without its value |

## All flags

From `convertly formats --help`:

| Flag            | Value    | Description                                       |
| --------------- | -------- | ------------------------------------------------- |
| `--from`        | FORMAT   | Only this source format.                          |
| `--to`          | FORMAT   | Only sources that convert to FORMAT.              |
| `--group`       | CATEGORY | Only this category (image, audio, ...).           |
| `--converter`   | NAME     | Only this converter, with its options.            |
| `--all`         |          | Also list missing tools and how to install them.  |
| `--json`        |          | Print the result as JSON on stdout.               |
| `--no-color`    |          | Print without colour or escapes.                  |
| `-h`, `--help`  |          | Show this message and exit.                       |
