# The wizard and the target picker

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-13 | 2026-12-20 | [Denys Shevchenko](https://github.com/LilConsul) |

You do not need to remember any flags to convert a file. In a terminal, convertly asks for what you
left out:

| You type                    | convertly asks for                         |
| --------------------------- | ------------------------------------------ |
| `convertly`                 | the file, the target and the options       |
| `convertly FILE`            | the target                                 |
| `convertly FILES... -r`     | one target for the whole batch             |

Questions are asked only when both stdin and stdout are a terminal, and never with `--json`. In a
script or a pipe, the same commands print the help or an error instead, so nothing ever waits for
an answer that cannot come. Ctrl+C at any question stops convertly with exit `130`.

## The wizard: convertly with no arguments

```sh
convertly
```

![The convertly wizard](img/wizard.gif)

It asks three things:

1. **File to convert.** A file browser that starts in the current folder. It lists the subfolders
   and the files convertly can convert, newest first, with their format and size. Enter opens a
   folder or picks a file, `..` goes up, and typing filters the list by name. The last entry,
   `Type a path...`, asks for a path instead. A file that cannot be converted is reported, and the
   browser asks again.
2. **Convert to.** The formats the file can become, its own format first (`png (keep format)`).
   Targets this machine cannot produce are shown greyed out, with the reason.
3. **Change options?** No keeps the defaults. Yes asks each of the converter's options that apply to
   the chosen target; an empty answer keeps the default, and a value is checked as you type.

Then it converts, and prints the command that does the same without questions:

```text
? File to convert: photo.png
? Convert photo.png (png) to: jpg
? Change options? Yes
? resize - Fit within WIDTHxHEIGHT, keeping aspect ratio. Never upscales. 1600x1600
? quality - Encoding quality for JPEG and AVIF. 85
? strip_metadata - Remove EXIF (camera, GPS), comments and other metadata. The colour profile is kept. Yes
✓ photo.png → photo.jpg  102 kB → 397 kB (+290%)  0.1 s
Next time: convertly photo.png -t jpg --resize 1600x1600 --quality 85
```

Outside a terminal, `convertly` with no arguments prints `convertly --help` and exits `2`.

## Pick the target

Give a file without `-t`, and convertly asks only for the target:

```sh
convertly photo.png
```

![Picking the target](img/picker.gif)

```text
? Convert photo.png (png) to: jpg
✓ photo.png → photo.jpg  102 kB → 641 kB (+529%)  0.1 s
```

Options you typed narrow the list to the targets they fit. `convertly photo.png --quality 85` offers
`avif`, `heic` and `jpg` when their encoders are available. When the options fit no target, the
error comes at once, before any question.

A bare `-t` with no format asks too: `convertly photo.png -t`.

Outside a terminal, a missing target is an error that lists the choices (exit `2`):

```text
Error: --to needs a format. photo.png (png) can become: png (keep format), avif, bmp, gif, heic, ico, j2k, jp2, jpg, pbm, pcx, pdf, pgm, ppm, qoi, tga, tiff, webp
```

### For a batch

A batch without `-t` asks one question for all its files. The formats most files can become come
first, with how many of the files can become each:

```sh
convertly icons -r -o out
```

![Picking the target of a batch](img/batch-picker.gif)

```text
? Convert 5 files to: jpg: 5 of 5 files
✓ arrow.bmp  → arrow.jpg  -94%
✓ home.png   → home.jpg  +126%
✓ gear.png   → gear.jpg  +178%
✓ logo.png   → logo.jpg  +106%
✓ banner.gif → banner.jpg  +425%
5 converted, 0 skipped, 0 failed in 2.1 s · 66.8 kB → 59.3 kB (-11%)
```

Everything else works like a batch with `-t`: see [Convert many files at once](convert.md#convert-many-files-at-once).

## convertly FILE

`convertly FILE` is short for `convertly convert FILE`: any first word that is not a command
(`convert`, `formats`, `completion`, `version`) is taken as a file. So these are the same:

```sh
convertly photo.png -t jpg
convertly convert photo.png -t jpg
```

Write `convert` out when a file is named like a command, such as a file called `formats`. The
wizard does this for you in the command it prints.
