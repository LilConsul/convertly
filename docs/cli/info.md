# convertly info

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-14 | 2026-12-20 | [Denys Shevchenko](https://github.com/LilConsul) |

`info` shows what a file really is: its format, size, details such as dimensions, colour mode and
EXIF, and the formats it can become on this machine.

```sh
convertly info photo.jpg
```

```text
photo.jpg
  Format          JPEG (jpg), image
  Size            2.1 MB (2093411 bytes)
  Dimensions      4032 x 3024
  Colour mode     RGB
  Bit depth       8
  EXIF            yes
  Orientation     rotated 90 deg (EXIF 6)
  GPS             present
  Colour profile  sRGB IEC61966-2.1
  Can become      avif, bmp, gif, heic, ico, j2k, jp2, pbm, pcx, pdf, pgm, png, ppm, qoi, tga, tiff, webp
```

The format comes from the content, never the extension. When they disagree (a `photo.png` that is
really a JPEG), a warning line follows the details. The details come from the converters that are
available on this machine; a format with no such converter shows only its format and size.
`Orientation` appears when EXIF asks for a rotation or a mirror, and `GPS` tells whether the file
carries a location, which `convertly` strips on conversion unless told otherwise.

Several files can be given. A file that is missing, empty or not recognised is reported in place
of its details, as `Error: FILE: reason`; the others are still shown, and the exit status is 3.
The output has no colour. In a terminal it uses `×` and `°`; piped, with `--no-color` or with
`NO_COLOR` set, it is ASCII (`x` and `deg`).

## JSON

`--json` prints one object, or a list when several files are given:

```json
{
  "file": "photo.jpg",
  "format": "jpg",
  "label": "JPEG",
  "category": "image",
  "size": 2093411,
  "extension_format": "jpg",
  "extension_matches": true,
  "details": {"Dimensions": "4032 × 3024", "Colour mode": "RGB"},
  "can_become": ["bmp", "gif", "pdf", "png", "tiff", "webp"]
}
```

`extension_format` is the format the extension names (`null` when it names none) and
`extension_matches` is false only when that differs from `format`. A file that could not be read
has `{"file": ..., "error": {"code": "invalid_input", "message": ..., "errors": [], "suggestions": []}}`
instead: the error object has the same shape as `convert`'s.
