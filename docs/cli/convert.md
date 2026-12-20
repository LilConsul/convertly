# convertly convert

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-13 | 2026-12-20 | [Denys Shevchenko](https://github.com/LilConsul) |

`convert` turns files into another format. Give it one file for a single conversion, or several
files, globs or folders for a batch that runs in parallel.

`convert` is the default command, so `convertly photo.png -t jpg` and
`convertly convert photo.png -t jpg` do the same thing. The pages use the short form. Write
`convert` out only when a file has the same name as a command (`convertly convert formats -t jpg`).

> [!NOTE]
> On Windows, a bare `convert` runs the system `convert.exe` (a FAT to NTFS disk tool).
> Always start the command with `convertly`.

The examples below were run in the demo folder described in the [CLI overview](README.md#the-examples).

- [Convert one file](#convert-one-file)
- [Convert a link](#convert-a-link)
- [Converter options](#converter-options)
- [WebP](#webp)
- [Video](#video)
- [Audio](#audio)
- [Structured data](#structured-data)
- [Unlock a PDF](#unlock-a-pdf)
- [PDF to images](#pdf-to-images)
- [PDF to text and Markdown](#pdf-to-text-and-markdown)
- [Images to PDF](#images-to-pdf)
- [Choose where the result goes](#choose-where-the-result-goes)
- [Convert many files at once](#convert-many-files-at-once)
- [Name the results](#name-the-results)
- [When the result already exists](#when-the-result-already-exists)
- [Convert in place with --replace](#convert-in-place-with---replace)
- [Preview with --dry-run](#preview-with---dry-run)
- [Failures and --fail-fast](#failures-and---fail-fast)
- [Output modes](#output-modes)
- [Errors and exit codes](#errors-and-exit-codes)
- [All flags](#all-flags)

## Convert one file

Name the file and the target format with `-t` (or `--to`):

```sh
convertly photo.png -t jpg
```

```text
✓ photo.png → photo.jpg  102 kB → 641 kB (+529%)  0.2 s
```

![Converting one file](img/convert.gif)

The result is written next to the input as `<stem>.<target>`. The line shows the input and output
sizes, the change in size and how long it took.

Leave `-t` out in a terminal and convertly asks for the target: see
[The wizard and the target picker](wizard.md#pick-the-target). Outside a terminal (a script, a pipe)
it stops with the list of targets instead:

```text
Error: --to needs a format. photo.png (png) can become: png (keep format), avif, bmp, gif, heic, ico, j2k, jp2, jpg, pbm, pcx, pdf, pgm, ppm, qoi, tga, tiff, webp
```

To find out what a file can become before converting it, use
[`convertly formats photo.png`](formats.md#look-one-thing-up).

## Convert a link

Give a link instead of a file, and convertly downloads it first:

```sh
convertly "https://www.python.org/static/img/python-logo.png" -t jpg
```

```text
python-logo.png -> python-logo.jpg  15.8 kB -> 5.8 kB (-63%)  0.0 s
```

Quote the link: most shells give `&` and `?` a meaning of their own. The result goes to the current
folder, or to `-o DIR`, and takes its name from the server or the link. The download itself is
temporary and always deleted.

- Only `http` and `https` links work, one per command. A link cannot be combined with other files or with
  `--replace`, and one with a user name or password in it is refused.
- A file over `CONVERTLY_MAX_INPUT_SIZE` (200 MB by default) is refused before it is downloaded, or at
  the limit when the server does not tell its size.
- A server that does not answer for 30 seconds is an error. Every download problem exits `3`.
- `--dry-run` downloads the file too: its format is in its content.

A link to a page that shows a picture is not a link to the picture:

```text
Error: the link opens a web page, not a file; copy the file's own link
```

To convert an image you copied, use [`convertly clip`](clip.md).

## Converter options

Each converter adds its own options, such as `--quality` or `--resize` for images. They work like
any other flag:

```sh
convertly photo.png -t jpg --resize 1600x1600 --quality 85
```

```text
✓ photo.png → photo.jpg  102 kB → 397 kB (+290%)  0.1 s
```

To list them, ask `--help` with a file and a target: the options of that converter come first, in
their own panel, `Image options (only for PNG → JPG)` here, under a short description of the
converter: what it keeps and what it drops. With a file and no target, `--help` shows how to ask for
them.

```sh
convertly photo.png -t jpg --help
```

[`convertly formats image`](formats.md#see-a-converters-options) lists them too. An option that does
not apply to the target is an error, and a typo gets a "did you mean":

```text
PS> convertly photo.png -t png --quality 80
Error: Invalid options for image
  --quality: Value error, quality only applies to avif, jpg output

PS> convertly photo.png -t jpg --qualty 80
Error: No such option '--qualty'. (Did you mean one of: '--quality', '--quiet', '--update'?)
Options for image: --resize, --strip-metadata/--no-strip-metadata, --quality
Try 'convertly convert -h' for help.
```

Converting a single file to its own format (`-t png` for a png) re-encodes it with new options,
such as a smaller size. The result is `photo-1.png`, because an output never replaces its input.
In a batch, files already in the target format are skipped instead.

## Fonts

Convert TTF or OTF to WOFF or WOFF2, or switch between the two web formats.
Convertly preserves the outlines, so a web font made from a TTF can go back to
TTF and one made from an OTF can go back to OTF. Both desktop targets appear
for web fonts because the file extension alone cannot tell which one fits.
Direct TTF to OTF and OTF to TTF conversions are unsupported.

TTC collections are input only. Convertly takes the first font by default.
Use `--index 1` for the second font. The same outline restriction applies to
the selected font.

Use `--subset` to keep the characters you need. Pass literal text such as
`"Café"`, a comma-separated list such as `U+0041-005A,U+00E9`, or `latin` for
Basic Latin and Latin-1 Supplement (U+0000–00FF). The font can also keep glyphs
needed to draw those characters. Use `--drop-hinting` to remove instructions
that adjust rendering at small sizes. Both options work with the original
format as the target.

## WebP

Converting to `webp` does not use a fixed quality. The converter searches for the smallest WebP
whose similarity to the original (SSIM, 0 to 1) stays at or above `--min-ssim`, and it keeps the
smaller of the best lossy and the lossless encode. The result line then says what it chose and what
it saved:

```sh
convertly photo.jpg -t webp
```

```text
photo.jpg -> photo.webp  147 kB -> 74.1 kB (-50%)  1.5 s, lossy, quality 47, SSIM 0.970
```

The options:

- `--mode auto|lossy|lossless`: `auto` (the default) tries both and keeps the smaller; the other two
  force one.
- `--min-ssim FLOAT`: the lowest similarity the result may have, from 0.5 to 1.0. Without it, the
  `CONVERTLY_DEFAULT_MIN_SSIM` setting applies (0.97).
- `--target-size SIZE`: the largest size the result may have, such as `200kB`. The converter picks
  the best quality that fits, so it cannot be combined with `--min-ssim` or `--mode lossless`. If
  even quality 1 is larger, the command fails with exit status 2 and names the smallest size it
  reached:

```text
PS> convertly photo.jpg -t webp --target-size 10
Error: Cannot reach 10 B: the smallest WebP at quality 1 is 14.4 kB
```

A file that is already well compressed can come out bigger: the line then shows a positive change
(`+8%`) instead of a saving, and the conversion still succeeds. Batch lines, the batch summary's
per-item `report` in `--json`, and the single-file `--json` object carry the same report
(`kind`, `mode`, `quality`, `ssim`, `saved_percent`).

## Video

A video becomes another video, a `gif` or animated `webp`, or only its sound (`mp3`, `m4a`, `opus`, ...);
a `gif` becomes a video. It needs ffmpeg: when there is none, convertly offers to download it
([`convertly install`](install.md)).

```sh
convertly "clip 1.mp4" -t webm
```

```text
✓ clip 1.mp4 → clip 1.webm  2.4 MB → 2.6 MB (+10%)  3.4 s
```

- `--start` and `--duration` take a part of it: `--start 1:30 --duration 10`.
- `--resize 1280x720` makes the picture smaller, never larger. Turned phone videos come out upright.
- `--crf` sets the quality and `--preset fast` or `slow` trades time for size. `--mute` leaves the sound out.
- The picture is always encoded again, so a long video takes a while, also from `mkv` to `mp4`. The first
  video and the first audio stream are used; subtitles are left out.
- A gif is at most 480 pixels wide at 12 frames a second unless `--resize` or `--fps` says otherwise; long
  ones get very large.
- Title, camera and GPS data are removed, like in images; `--no-strip-metadata` keeps them.

At most one hour of a video is converted (`CONVERTLY_MAX_MEDIA_SECONDS`), for at most 15 minutes
(`CONVERTLY_MEDIA_TIMEOUT_SECONDS`); of a longer file, take a part.

```text
Error: start is 99 s, but the file is 6 s long
```

[`convertly formats video`](formats.md) lists every pair and option.

## Audio

An audio file becomes `mp3`, `m4a`, `aac`, `ogg`, `opus`, `wav`, `flac`, `alac` or `aiff`. Like video, it needs
ffmpeg ([`convertly install`](install.md)).

```sh
convertly song.flac -t mp3 --bitrate 320k
```

- `--bitrate` sets the size and quality of `mp3`, `m4a`, `aac`, `ogg` and `opus`. The other formats are
  lossless and refuse it.
- `--sample-rate 44100` and `--channels 1` (mono) or `2` (stereo) change the sound itself. A rate the format
  does not have is refused with the list of those it has.
- `--normalize` brings the loudness to the broadcast level (EBU R128, -23 LUFS).
- `--start` and `--duration` take a part of it: `--start 1:30 --duration 10`.
- Title, artist and other tags are kept, unlike in video, and so is a JPEG or PNG cover in `mp3`, `m4a`,
  `flac`, `alac` and `aiff`. `--strip-metadata` removes them.
- `alac` (Apple Lossless) is written as an `.m4a` file. `wav` and `aiff` have 16 bits per sample.

The limits on length and time are those of [video](#video). [`convertly formats audio`](formats.md) lists
every pair and option.

## Structured data

`json`, `yaml`, `toml`, `xml` and `plist` (Apple property list) convert into each other:

```sh
convertly config.yaml -t toml
```

- `--indent 4` sets the spaces per level (not for `plist`), and `--sort-keys` sorts the keys.
- What the target cannot hold fails and names the key, for example `null` in `toml` and `plist`:

  ```text
  Error: TOML cannot hold null (at server.port); set the null option to empty or omit to convert it anyway
  ```

- `--null empty` writes `null` as an empty text, and `--null omit` leaves the key or list item out (only for
  `toml` and `plist`). Check the result: a program may read a missing or empty value differently.

- `toml` also needs a table at the top level, not a list.
- Comments are not kept, also when a file is converted to its own format.
- Dates and binary data (as base64) become text where the target has no such type, and so do YAML keys that
  are not text.
- A YAML file with several documents is refused, and so are tags that ask for anything but plain data.

XML has only elements, attributes and text, so it follows a few rules:

- A key starting with `@` is an attribute, and `#text` is the text next to attributes or elements.
  `--attribute-prefix` changes the `@`.
- XML needs one root element. Data with a single top-level key uses that key; anything else goes into
  `<root>`, or the name given with `--root`.
- A key that is not a valid XML name, such as `first name`, `$schema` or `test:unit` (a namespace prefix
  that is not declared), becomes a `<key>` element with the
  key in its `name` attribute. Reading that XML back gives `key` and `@name`, not the original key.

  ```xml
  <key name="first name">Ada</key>
  ```

- Spaces around a text are dropped when XML is read, and text between elements is joined into one `#text`.
- A list repeats its element. A list without a key of its own, at the top or directly in another list,
  uses `<item>`. An empty list becomes an empty element.
- From XML, every value is text (`"80"`, not `80`), an empty element is `null` (an empty text in `toml` and `plist`), and an element that appears once
  is not a list. Files that declare entities are refused.

## Unlock a PDF

Choose PDF as the target to write a decrypted copy. A PDF that already opens without a password
can also be copied with its print and copy restrictions removed.

```text
> convertly locked.pdf --to pdf
? Password for locked.pdf:
locked.pdf -> locked-1.pdf  1.2 kB -> 629 B (-49%)  0.0 s
```

Convertly asks automatically when it needs a PDF password in an interactive terminal, including
when run through the wizard or with `--replace`. The prompt hides the password as you type.
`--dry-run` plans the output without asking for a password. With `--json` or without a terminal,
an encrypted PDF that needs a password reports `password_required`. A missing or incorrect
password exits with code 3, including in a batch with other failures. Batches report each
file's error. Other batch failures use exit code 4.

For multiple PDFs, use `--replace` to unlock them in place. Each successfully converted original
moves to the trash. Ordinary batches skip files already in the target format. To keep the originals
and write separate copies, run the single-file command for each PDF.

## PDF to images

Choose `png`, `jpg`, `webp` or `tiff` as the target to render the pages of a PDF:

```sh
convertly report.pdf -t png
```

```text
report.pdf -> report.zip  1.1 MB -> 482 kB (-57%)  0.8 s, 12 files zipped
```

Each page becomes one image, and several pages come back as one ZIP. The page numbers in the names
are padded to the same width, so they sort in page order: `page-01.png` to `page-12.png`. A single
page is written as it is (`report.png`), and `tiff` puts every page into one multi-page TIFF
(`report.tiff`) instead of a ZIP. Each `webp` page is the smallest WebP that keeps the
`CONVERTLY_DEFAULT_MIN_SSIM` similarity, as in [WebP](#webp); the WebP options do not apply here.

The options:

- `--dpi N`: the rendering resolution, 150 by default. An A4 page at 150 DPI is 1240 × 1754 pixels.
  A page that would have more pixels than `CONVERTLY_MAX_IMAGE_PIXELS` (100 million by default)
  fails as too large, and so do selected pages that together have more than five times that
  (500 million, about 230 A4 pages at 150 DPI). Both are checked before any page is rendered.
- `--pages LIST`: the one-based pages to render, such as `1-3,5`, each once. Spaces around the
  commas are fine. Without it, every page is rendered.

```sh
convertly report.pdf -t jpg --pages "1-3, 12" --dpi 72 -o small
```

```text
report.pdf -> report.zip  1.1 MB -> 112 kB (-90%)  0.3 s, 4 files zipped
```

The ZIP holds `page-01.jpg`, `page-02.jpg`, `page-03.jpg` and `page-12.jpg`: the padding follows the
document's page count, not the selection's. A page the document does not have, or a range that runs
backwards, is a usage error (exit `2`):

```text
PS> convertly report.pdf -t png --pages 13
Error: Page numbers must be between 1 and 12.

PS> convertly report.pdf -t png --pages 3-1
Error: Invalid options for pdf_to_image
  --pages: Value error, Page ranges must be ascending
```

An encrypted PDF asks for its password as in [Unlock a PDF](#unlock-a-pdf), and with `--json` or
without a terminal it reports `password_required`.

## PDF to text and Markdown

Choose `md` or `txt` as the target to extract the text of a PDF. This run used
`test-files/documents/basic.pdf` from the repository:

```sh
convertly basic.pdf -t md
```

```text
basic.pdf -> basic.md  106 kB -> 263 B (-100%)  0.3 s, text match 100%, structure OK (Similarity estimate, not a guarantee.)
```

Markdown keeps the headings (from larger fonts), bulleted and numbered lists, and tables drawn with
ruling lines, as pipe tables. Plain text keeps the same blocks without markup, with table cells
separated by tabs. Words split across lines by a hyphen are joined, and two-column pages are read
column by column. Images are dropped, and there is no OCR: a scanned PDF, whose pages are pictures
of text, fails with `invalid_input`.

The options:

- `--pages LIST`: the one-based pages to extract, as in [PDF to images](#pdf-to-images).
- `--check-fidelity` / `--no-check-fidelity` (`md` only, on by default): compare the Markdown with
  the PDF's text and add a report to the summary: how many of the words match, and warnings for
  a page whose text is mostly missing, tables or images not kept, text out of order and characters
  that could not be decoded. It is an estimate, not a guarantee.

An encrypted PDF asks for its password as in [Unlock a PDF](#unlock-a-pdf).

## Images to PDF

Choose `pdf` as the target to place an image on a PDF page:

```sh
convertly photo.png -t pdf
```

```text
photo.png -> photo.pdf  116 kB -> 117 kB (+1%)  0.4 s
```

Every image format convertly reads can become a PDF. Each
image becomes its own one-page PDF, made from its first frame (of an animated GIF or WebP, or of a
multi-page TIFF), and turned upright as its EXIF orientation asks. A JPEG's compressed image is
copied in as it is, unless its EXIF asks for a mirror, so it loses no quality. Other images, JPEG
2000 included, are stored losslessly.

The options:

- `--strip-metadata/--no-strip-metadata`: on by default, it leaves out the image's EXIF (camera
  details, GPS location), XMP, comments and anything appended after a JPEG's image data; the colour
  profile stays. `--no-strip-metadata` copies a JPEG in whole, metadata included.
- `--page-size fit|a4|letter`: `fit` (the default) makes the page the size of the image at its DPI,
  or at 96 DPI when the file names none. `a4` and `letter` scale the image to the largest size that
  fits the page and centre it. A PDF page is at least 3 points (about 1 mm) on each side, so a
  tiny image, such as an icon saved at 300 DPI, needs `a4` or `letter`.
- `--margin POINTS`: the smallest space left on each side, in PDF points (72 per inch, so `36` is
  half an inch); 0 by default. With `fit` it adds a border around the image.

```sh
convertly photo.jpg -t pdf --page-size a4 --margin 36 -o a4
```

```text
photo.jpg -> photo.pdf  155 kB -> 157 kB (+1%)  0.3 s
```

On A4 or Letter, margins that leave no room for the image are a usage error (exit `2`):

```text
PS> convertly photo.png -t pdf --page-size letter --margin 400
Error: Invalid options for image_to_pdf
  Value error, Margins must leave room for the image
```

## Subtitles

Choose `srt`, `vtt`, `ass`, `ssa` or `sub` (MicroDVD) as the target to convert subtitles, or the
same format to shift or re-encode them:

```sh
convertly movie.srt -t vtt
```

```text
movie.srt -> movie.vtt  1.7 kB -> 1.7 kB (0%)  0.1 s
```

The timings carry over to the millisecond, except that ASS and SSA store hundredths. The same
format as target, such as `-t srt` for an `.srt` file, keeps the text of every subtitle as it is,
tags and all, and WebVTT also keeps its header, `NOTE`, `STYLE` and `REGION` blocks, cue names and
cue settings (such as `align:start`). Another format as target keeps bold, italic and underline,
and strikeout where it has one (`vtt` has not), but drops colours, fonts and positions; only blocks
such as `{\an8}` in `srt` text carry over to `ass` and `ssa`. A cue whose timings cannot be read is
left out, as in a browser (`vtt` to `vtt` keeps it as it is). The result is always UTF-8. A
subtitle file is recognized by its extension and then checked by how it starts; an `.ass` file
must have a `[V4+ Styles]` section and an `.ssa` file a `[V4 Styles]` one, since that is what tells
them apart.

Some text cannot carry over exactly. In `srt`, `ass` and `ssa` text, a backslash before `N`, `n` or
`h` is a line break or a space, so `C:\new` in an `srt` file becomes two lines in another format.
`ass` and `ssa` get a brace as `\{`, which players built on libass show as a brace. MicroDVD styles
whole lines only, so a style on part of a line is dropped, and its `|` becomes a line break.

The options:

- `--encoding NAME`: the encoding of a file without a byte-order mark, `utf-8` by default. Older
  files are often in an 8-bit encoding such as `cp1251` (Cyrillic) or `cp1250` (Central European);
  a file that is not valid in the chosen encoding fails. A byte-order mark always wins.
- `--shift SECONDS`: moves every subtitle, such as `-1.5` for one and a half seconds earlier.
  Timestamps inside WebVTT text, such as `<00:03.500>`, move with it. Subtitles that would end
  before the start are dropped and the rest start at `0` at the earliest.
- `--fps N`: the frame rate of MicroDVD files, which count frames instead of time. It is needed for
  `sub` output, and for `sub` input that does not state its rate on its first line; a rate the file
  states wins. It applies only when one side is `sub`.

```text
PS> convertly old.srt -t vtt
Error: The file is not valid utf-8 text; set the encoding option, such as cp1251.

PS> convertly old.srt -t vtt --encoding cp1251 --shift -1.5 -o fixed
old.srt -> old.vtt  1.7 kB -> 1.9 kB (+12%)  0.1 s

PS> convertly movie.srt -t sub
Error: Invalid options for subtitles
  --fps: Value error, fps is needed for MicroDVD (sub) output

PS> convertly movie.srt -t sub --fps 23.976
movie.srt -> movie.sub  1.7 kB -> 779 B (-53%)  0.1 s
```

The `sub` file starts with `{1}{1}23.976`, so it can be read back without `--fps`.

## Choose where the result goes

`-o DIR` (`--output-dir`) writes the result into another folder, creating it when needed:

```sh
convertly photo.png -t jpg --resize 800x800 -o small
```

Three more flags act on the result:

- `--keep-times` gives the result the input's access and modification times.
- `--open` opens the result in its default app when the conversion is done.
- `--reveal` shows it in the file manager instead.
- `--notify` shows one desktop notification when the command ends, for one file or a whole batch: what was
  converted, what failed, or that nothing was. It is a Windows toast, a macOS notification or `notify-send`
  on Linux. It does nothing with `--dry-run` or after Ctrl+C, and a notification that cannot be shown
  prints a warning and never changes the output or the exit code.
- Before that, once it knows what it converts, `--notify` also says that it started: "Converting
  photo.jpg to PNG" or "Converting 10 files to PNG", with the folder's name, or "in several folders".
  A run that stops before that, on a mistake in the command or with nothing to convert, only sends the
  notification at the end. On Windows the notification at the end replaces the one at the start, so the
  notification centre keeps one per run; macOS and Linux show both. The start never holds up the
  conversion, and if it cannot be shown nothing is printed.

## Convert many files at once

Several files, a glob, a folder with `-r`, or any mix of them make a batch:

```sh
convertly a.png A.bmp -t jpg               # several files
convertly "photos/*.png" -t jpg -o out     # a glob
convertly photos -r -t jpg -o thumbs       # a folder and every folder in it
convertly "*.png" icons -r -t jpg -o out   # a mix
```

![A batch conversion](img/batch.gif)

```sh
convertly photos -r -t jpg -o thumbs --resize 320x320 --quality 80
```

```text
↷ 2025/trip_1.jpg  already jpg
↷ 2025/trip_2.jpg  already jpg
↷ 2025/trip_3.jpg  already jpg
↷ 2025/trip_4.jpg  already jpg
↷ 2025/trip_5.jpg  already jpg
✓ img_04.png      → img_04.jpg  -90%
✓ img_10.png      → img_10.jpg  -93%
...
✓ img_03.png      → img_03.jpg  -89%
12 converted, 5 skipped, 0 failed in 2.9 s · 1.2 MB → 110 kB (-91%)
  skipped  2025/trip_1.jpg  already jpg
  skipped  2025/trip_2.jpg  already jpg
  skipped  2025/trip_3.jpg  already jpg
  skipped  2025/trip_4.jpg  already jpg
  skipped  2025/trip_5.jpg  already jpg
```

While it runs, a terminal shows a bar for the whole batch and one for each file in progress. Each
file gets a line when it ends, in the order they finish, then a summary lists what was skipped or
failed.

What goes into a batch:

- **Quote globs** (`"*.png"`, `"photos/**/*.jpg"`), so every shell hands them to convertly as typed.
  A glob that matches nothing is an error: `Error: no files match *.zzz`.
- **A folder needs `-r`** (`--recursive`), which takes every file in it and in its subfolders.
  Without it: `Error: photos is a folder, not a file` and `add -r to convert the files in it`.
- **Hidden files are left out** (names starting with `.`, and everything in hidden folders). A file
  you name on its own is always kept.
- **Earlier results are left out**: a folder or glob never picks up files inside the `-o` folder,
  so `convertly . -r -t jpg -o out` can run again without converting its own output.
- **Files already in the target format are skipped** (`already jpg`; with
  [`--replace`](#convert-in-place-with---replace) they are re-encoded instead), and so are files that cannot
  become it (`txt -> jpg is not supported`). Skipped files do not make the batch fail.
- **An option applies where it fits.** An option that does nothing for some files is dropped for
  those files, and the summary says so. `convertly icons -r -t png --quality 80 -o q` converts
  `arrow.bmp` and `banner.gif` and ends with `--quality not used for: arrow.bmp, banner.gif`.

Without `-o`, each result lands next to its input. With `-o DIR`, results keep the folder structure
below the folder you named: `photos -r -o thumbs` writes `photos/2025/trip_1.png` to
`thumbs/2025/trip_1.<ext>`, and `.` keeps every path (`out/photos/img_01.jpg`).

`-j N` (`--jobs`) sets how many files convert at once. The default is one per CPU; `-j 1` converts
one file after another.

Leave `-t` out in a terminal and convertly asks for the target of the whole batch, listing the
formats most files can become first: see [The wizard and the target picker](wizard.md#pick-the-target).

### Clashes are numbered

Two files that would write the same output get numbered names instead of replacing each other.
Files are taken in sorted order: the first keeps the plain name, the next get `-1`, `-2`, and so on.
On Windows and macOS names that differ only in case clash too:

```sh
convertly a.png A.bmp -t jpg
```

```text
✓ A.bmp → A.jpg  -98%
✓ a.png → a-1.jpg  +284%
2 converted, 0 skipped, 0 failed in 1.7 s · 366 kB → 29.8 kB (-92%)
  a.png → a-1.jpg (renamed: a.jpg is taken)
```

An output never replaces an input, whatever the flags: an output that would land on one of the
inputs is numbered the same way. The one exception is
[`--replace`](#convert-in-place-with---replace), which is made to replace its inputs.

## Name the results

`--name` sets the output name. A plain name is enough for one file: `--name cover` writes `cover.jpg`.
A template builds the name from the input's, for one file or a batch. Put it in quotes, because
PowerShell gives `{` a meaning of its own:

| Placeholder    | Becomes                                         | For `photos/img_01.png -t jpg` |
| -------------- | ----------------------------------------------- | ------------------------------ |
| `{stem}`       | the input's name without its extension          | `img_01`                       |
| `{ext}`        | the target format's extension                   | `jpg`                          |
| `{source_ext}` | the input's extension                           | `png`                          |
| `{n}`          | the file's position in the sorted batch, from 1 | `1`                            |

A template with no dot gets `.{ext}` added, so `--name "{n}_{stem}"` writes `1_img_01.jpg`:

```sh
convertly "photos/*.png" -t jpg -o numbered --name "{n}_{stem}"
```

```text
✓ img_04.png → 4_img_04.jpg  +421%
✓ img_06.png → 6_img_06.jpg  +399%
...
✓ img_09.png → 9_img_09.jpg  +328%
12 converted, 0 skipped, 0 failed in 2.8 s · 1.2 MB → 5.8 MB (+378%)
```

```sh
convertly photo.png -t jpg --resize 640x640 --name "{stem}-small"
```

```text
✓ photo.png → photo-small.jpg  102 kB → 53.7 kB (-47%)  0.1 s
```

An unknown placeholder, or `--name` with nothing after it, is a usage error (exit `2`) that explains
the template:

```text
Error: name has unknown placeholder {bogus}; use {ext}, {n}, {source_ext}, {stem}
Give a name, and the extension is added: --name photo-small
Or build it from the input's name, in quotes: --name "{stem}-small"
  {stem}        the input's name without its extension
  {ext}         the target format's extension
  {source_ext}  the input's extension
  {n}           the file's number in a batch, from 1
```

Names that still clash after the template are [numbered](#clashes-are-numbered).

## When the result already exists

By default convertly never replaces a file. A result that already exists is an error for that file
(exit `3` for one file, `4` for a batch):

```text
Error: photo.jpg already exists
Pass --overwrite to replace it, or -o DIR to write it to another folder.
```

Pick one of three flags; they cannot be combined:

| Flag              | What happens to a file whose result exists                       |
| ----------------- | ---------------------------------------------------------------- |
| `--overwrite`     | converted again; the old result is replaced                      |
| `--skip-existing` | left alone (`skipped photo.png: photo.jpg exists`)               |
| `--update`        | converted only when the input is newer than the result           |

`--skip-existing` is the way to finish a batch that stopped or had failures: it converts only what is
missing. `--update` suits a folder you keep editing. Here only `logo.png` changed since the last run:

```sh
convertly icons -r -t jpg -o out --update
```

```text
↷ arrow.bmp   arrow.jpg is up to date
↷ banner.gif  banner.jpg is up to date
↷ gear.png    gear.jpg is up to date
↷ home.png    home.jpg is up to date
✓ logo.png   → logo.jpg  +106%
1 converted, 4 skipped, 0 failed in 0.1 s · 4.1 kB → 8.5 kB (+106%)
  skipped  arrow.bmp  arrow.jpg is up to date
  skipped  banner.gif  banner.jpg is up to date
  skipped  gear.png  gear.jpg is up to date
  skipped  home.png  home.jpg is up to date
```

A skipped file is not a failure: the run still exits `0`.

## Convert in place with --replace

`--replace` converts each file in place: once a file's result is written, its original goes to the
system trash. Originals are never deleted, so you can restore them from the trash. It works for one
file and for a batch:

```sh
convertly "photos/*.jpg" -t jpg --quality 70 --replace   # recompress, originals to the trash
convertly a.png a.jpg -t jpg --replace
```

```text
✓ a.png → a-1.jpg  +178%
✓ a.jpg → a.jpg  -57%
2 converted, 0 skipped, 0 failed in 2.1 s · 25.0 kB → 20.6 kB (-17%) · 2 originals moved to trash
  a.png → a-1.jpg (renamed: a.jpg is taken)
```

What changes with `--replace`:

- **Files already in the target format are re-encoded under their own name**, not skipped. The new
  file is written first to a hidden `.<name>.convertly-replace` next to the original, and takes the
  original's name once the original is in the trash.
- **Other outputs are still never replaced.** Above, `a.jpg` is re-encoded in place, so `a.png`
  becomes `a-1.jpg` instead of overwriting it. `--overwrite`, `--skip-existing` and `--update` still
  decide what happens to an output that exists, and a skipped file keeps its original.
- **The trash comes last.** If the original cannot go to the trash, both files stay, that file
  fails with `converted, but could not move a.png to the trash: ...`, and the run exits `4`. Ctrl+C
  and `--fail-fast` never trash a file whose conversion did not finish.
- **On Windows, convertly checks that the trash kept the file.** Where Windows has no Recycle Bin
  (a USB stick, a network share) or the file is too big for it, Windows would delete the original
  for good without saying so. convertly notices, puts the original back and fails that file. On a
  drive without hard links (FAT, some network shares) it cannot check, so it moves nothing there:
  each file fails with `cannot tell whether the trash on this drive keeps files (...)`.
- **If the original went to the trash but the re-encoded result cannot take its name** (a locked
  file, say), the file fails with code `rename_failed` and the message tells you where the result
  is: `a.jpg was moved to the trash, but the result could not take its name (...); it is at
  .a.jpg.convertly-replace`.
- **It cannot be combined with `-o` or `--name`** (exit `2`):
  `Error: --replace converts in place, so it cannot be combined with -o or --name`.

Try it with `--dry-run` first: each line that would send its original to the trash ends with
`(original to trash)`.

```sh
convertly a.png a.jpg -t jpg --replace --dry-run
```

```text
a.jpg -> a.jpg  (image, strip_metadata=true)  (original to trash)
a.png -> a-1.jpg  (image, strip_metadata=true)  (original to trash)
```

With `--json`, each item gets `"trashed": true` once its original is in the trash, and a dry run
marks the items as `"in_place": true`.

After a failure or a stop, the usual hint to rerun with `--skip-existing` would re-encode the files
that were already done, since their output is the file itself. So a run that re-encoded files in
place says so instead, and you convert only the files that are left:

```sh
convertly "*.jpg" -t jpg --quality 70 --replace
```

```text
✗ broken.jpg  Cannot tell what kind of file broken.jpg is
✓ good.jpg   → good.jpg  -6%
1 converted, 0 skipped, 1 failed in 0.4 s · 718 kB → 677 kB (-6%) · 1 original moved to trash
  failed   broken.jpg  Cannot tell what kind of file broken.jpg is
1 failed. A rerun would re-encode the 1 file already done again; convert only the files not converted.
```

## Preview with --dry-run

`--dry-run` shows what would be written and writes nothing. For one file it prints the converter,
the options it would use and the output path:

```sh
convertly photo.png -t jpg --resize 800x800 -o small --dry-run
```

```text
converter: image
options: resize=800x800, strip_metadata=true
output: small\photo.jpg
```

For a batch it prints one line per file, with numbered names already resolved:

```sh
convertly . -r -t jpg -o out --dry-run
```

```text
A.bmp -> A.jpg  (image, strip_metadata=true)
a.png -> a-1.jpg  (image, strip_metadata=true)
already.webp -> already.jpg  (image, strip_metadata=true)
failed broken.png  Cannot tell what kind of file broken.png is
icons/arrow.bmp -> icons/arrow.jpg  (image, strip_metadata=true)
...
skipped notes.txt  txt -> jpg is not supported
photo.png -> photo.jpg  (image, strip_metadata=true)
skipped photos/2025/trip_1.jpg  already jpg
...
日本_photo.png -> 日本_photo.jpg  (image, strip_metadata=true)
```

A dry run exits like the real run would as far as planning can tell: `0` when the plan is fine, `4`
when a file already fails while planning (`broken.png` above), and `2` when no file can be
converted (each one is already in the target format or cannot become it).

## Failures and --fail-fast

A file that fails does not stop the others. The summary lists it, the run exits `4`, and the last
line tells you how to finish the job once you fixed the file:

```sh
convertly "*.png" icons -r -t jpg -o out
```

```text
✗ broken.png        Cannot tell what kind of file broken.png is
✓ icons/banner.gif → banner.jpg  +425%
✓ a.png            → a.jpg  +284%
✓ icons/home.png   → home.jpg  +126%
✓ icons/arrow.bmp  → arrow.jpg  -94%
✓ 日本_photo.png     → 日本_photo.jpg  +79%
✓ icons/logo.png   → logo.jpg  +106%
✓ icons/gear.png   → gear.jpg  +178%
✓ photo.png        → photo.jpg  +529%
8 converted, 0 skipped, 1 failed in 2.4 s · 192 kB → 754 kB (+293%)
  failed   broken.png  Cannot tell what kind of file broken.png is
1 failed. Fix it, then convert only what is missing: convertly *.png icons -r -t jpg -o out --skip-existing
```

`--fail-fast` stops starting new files after the first failure. Files already running finish, the
rest are reported as not started:

```sh
convertly "*.png" icons -r -t jpg -o out --overwrite --fail-fast -j 1
```

```text
✗ broken.png        Cannot tell what kind of file broken.png is
0 converted, 0 skipped, 1 failed in 0.0 s, 8 not started
  failed   broken.png  Cannot tell what kind of file broken.png is
Stopped at 1/9. Rerun to continue: convertly *.png icons -r -t jpg -o out --fail-fast -j 1 --skip-existing
```

Ctrl+C works the same way: the summary prints what finished, and the run exits `130`.

## Output modes

convertly picks the output from where it writes and from your flags:

| Mode  | When                                                                   | What you get                                                     |
| ----- | ---------------------------------------------------------------------- | ---------------------------------------------------------------- |
| rich  | stdout is a terminal                                                   | colour, symbols (`✓ ↷ ✗ →`), progress bars                       |
| plain | stdout is not a terminal (a pipe, a file), `--no-color`, or `NO_COLOR` set | the same lines in ASCII, no colour or escapes                |
| JSON  | `--json`                                                               | one JSON object on stdout, nothing else; never asks a question   |
| quiet | `-q` / `--quiet`                                                       | nothing on success                                               |

`--json` wins over `-q`. Errors go to stderr in rich, plain and quiet mode, and to stdout as JSON
with `--json`.

**Plain** reads well in logs and CI:

```sh
convertly icons -r -t png -o out --no-color
```

```text
skipped gear.png  already png
skipped home.png  already png
skipped logo.png  already png
converted arrow.bmp -> arrow.png  -96%
converted banner.gif -> banner.png  -21%
2 converted, 3 skipped, 0 failed in 1.8 s - 54.3 kB -> 5.8 kB (-89%)
  skipped  gear.png  already png
  skipped  home.png  already png
  skipped  logo.png  already png
```

**JSON** for one file is the result:

```sh
convertly photo.png -t jpg --json
```

```json
{"output": "photo.jpg", "source_format": "png", "target_format": "jpg", "converter": "image"}
```

A skipped file adds `"skipped": true` and a `reason` (`exists` or `up_to_date`). An error is an
object with a code, the message, field errors and suggestions:

```json
{"error": {"code": "unsupported", "message": "No conversion from png to mp4", "errors": [], "suggestions": ["png", "bmp", "gif", "jpg", "pdf", "tiff", "webp"]}}
```

For a batch it is one object with every file and a summary. `status` is `converted`, `skipped`,
`failed` or `not_started` (`planned` in a dry run), `code` says why a file was skipped or failed,
and `renamed_from` is set when a clash renamed the output:

```sh
convertly a.png A.bmp broken.png -t jpg -o j --json
```

```json
{"target": "jpg", "items": [{"source": "A.bmp", "output": "j\\A.jpg", "status": "converted", "converter": "image", "code": null, "message": null, "dropped": [], "renamed_from": null, "input_size": 360054, "output_size": 7109, "seconds": 0.5709037999999964}, {"source": "a.png", "output": "j\\a-1.jpg", "status": "converted", "converter": "image", "code": null, "message": null, "dropped": [], "renamed_from": "j\\a.jpg", "input_size": 5909, "output_size": 22689, "seconds": 0.5745463000002928}, {"source": "broken.png", "output": null, "status": "failed", "converter": null, "code": "invalid_input", "message": "Cannot tell what kind of file broken.png is", "dropped": [], "renamed_from": null, "input_size": 17, "output_size": null, "seconds": null}], "summary": {"converted": 2, "skipped": 0, "failed": 1, "not_started": 0}}
```

**Quiet** prints nothing when everything worked. Failures still reach stderr:

```text
PS> convertly a.png A.bmp -t jpg -o j -q
  failed   A.bmp  j\A.jpg already exists
  failed   a.png  j\a-1.jpg already exists
```

`-v` (`--verbose`) adds debug logs and how long each stage took; `--log-file PATH` appends a log to
a file.

## Errors and exit codes

Every error says what went wrong and, when it can, what would work:

```text
PS> convertly photo.png -t mp4
Error: No conversion from png to mp4
photo.png (png) can become: png (keep format), avif, bmp, gif, heic, ico, j2k, jp2, jpg, pbm, pcx, pdf, pgm, ppm, qoi, tga, tiff, webp

PS> convertly missing.png -t jpg
Error: missing.png not found
```

| Exit | Meaning                                                                                       |
| ---- | --------------------------------------------------------------------------------------------- |
| 0    | converted, or nothing left to do (files skipped because their result exists or is up to date) |
| 1    | unexpected error                                                                              |
| 2    | usage: unknown or unsupported format, invalid option, a folder without `-r`, a glob that matches nothing, a batch where every file is skipped as already in the target format or unable to become it |
| 3    | input problem: missing, unreadable, too large, output exists, or password required or incorrect |
| 4    | other batch failures |
| 5    | a required tool is missing                                                                    |
| 6    | the conversion failed or timed out                                                            |
| 130  | interrupted (Ctrl+C, also at a question)                                                      |

## All flags

From `convertly convert --help`, in the same groups:

### Output

| Flag                    | Value                  | Description                                                                        |
| ----------------------- | ---------------------- | ---------------------------------------------------------------------------------- |
| `-t`, `--to`            | TEXT                   | Target format, e.g. jpg.                                                           |
| `-o`, `--output-dir`    | PATH                   | Where to write.                                                                    |
| `--name`                | TEMPLATE               | Output file name, or a template in quotes, e.g. '{stem}-small'; also {ext}, {source_ext} and {n}. No dot: .{ext} is added. |
| `--overwrite`           |                        | Replace an existing output file.                                                   |
| `--skip-existing`       |                        | Leave a file alone when its output exists.                                         |
| `--update`              |                        | Convert a file only when it is newer than its output.                              |
| `--replace`             |                        | Convert in place; each original goes to the trash, never deleted.                  |
| `--keep-times`          |                        | Give the result the source's access and modification times.                        |

### Several files

| Flag                    | Value                  | Description                                                                        |
| ----------------------- | ---------------------- | ---------------------------------------------------------------------------------- |
| `-r`, `--recursive`     |                        | Convert the files in folders, and in their folders.                                |
| `-j`, `--jobs`          | INTEGER RANGE [x>=1]   | How many files to convert at once. Default: one per CPU.                           |
| `--fail-fast`           |                        | Stop starting files after the first failure.                                       |

### When done

| Flag                    | Value                  | Description                                                                        |
| ----------------------- | ---------------------- | ---------------------------------------------------------------------------------- |
| `--open`                |                        | Open the result when the conversion is done.                                       |
| `--reveal`              |                        | Show the result in the file manager when done.                                     |
| `--notify`              |                        | Show desktop notifications when the conversion starts and ends.                    |

### General

| Flag                    | Value                  | Description                                                                        |
| ----------------------- | ---------------------- | ---------------------------------------------------------------------------------- |
| `--dry-run`             |                        | Show what would be written, without writing it.                                    |
| `-q`, `--quiet`         |                        | Print nothing on success.                                                          |
| `-v`, `--verbose`       |                        | Show how long each stage took.                                                     |
| `--json`                |                        | Print the result as JSON on stdout.                                                |
| `--log-file`            | PATH                   | Append a log to PATH.                                                              |
| `--no-color`            |                        | Print without colour or escapes.                                                   |
| `-h`, `--help`          |                        | Show this message and exit.                                                        |

### The converter's own

`convertly FILE -t FORMAT --help` lists the options for that pair above these groups.
