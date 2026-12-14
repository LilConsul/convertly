# convertly compare

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-14 | 2026-12-14 | [Denys Shevchenko](https://github.com/LilConsul) |

`compare` puts two files side by side: how much bigger or smaller the second is, and, when both
are images, how alike they look. It is the way to check what a conversion did, for example a PNG
and the WebP made from it.

```sh
convertly compare photo.png photo.webp
```

```text
A           photo.png  png, 2.1 MB (2093411 bytes)
B           photo.webp  webp, 312 kB (311840 bytes)
Difference  -1.8 MB (-85%) from A to B
SSIM        0.9871
```

## Similarity

The score is SSIM (Wang et al. 2004) on 8-bit luminance, from 0 to 1, where 1 is identical. It
is the same measure `convert` uses to pick a WebP quality. About 0.97 and above is hard to tell
from the original by eye.

- Both files are decoded upright (EXIF orientation applied). Transparent pixels are laid on
  white, so pixels that are transparent in both images do not lower the score.
- When the sizes differ, B is resized to A's size (LANCZOS) and the output says so.
- An animation is scored on its worst frame. When the frame counts differ, only the first frame
  of each is compared.
- The score needs both files to be images and Pillow and NumPy installed (the `image` extra).
  Otherwise the sizes are still compared and the SSIM line says why there is no score, for
  example `No similarity score: only images are compared`.

In a terminal the output is coloured; piped, with `--no-color` or with `NO_COLOR` set, it is
plain ASCII.

## JSON

`--json` prints one object:

```json
{
  "a": {"file": "photo.png", "format": "png", "size": 2093411},
  "b": {"file": "photo.webp", "format": "webp", "size": 311840},
  "difference_bytes": -1781571,
  "difference_percent": -85.1,
  "ssim": 0.9871,
  "resized": false,
  "note": null
}
```

`difference_*` is B relative to A. `ssim` is `null` when there is no score, and `note` then says
why.

## Errors

A file that is unrecognised is not an error: its format shows as `unknown` and only the sizes are
compared. A file that is missing or empty is reported on stderr as
`Error: cannot read nope.png: ...` (the reason comes from the system) and the exit status is 3; with
`--json` the output is `{"error": {"code": "invalid_input", "message": ..., "errors": [], "suggestions": []}}`,
the same shape as `convert`. An image with more pixels than `CONVERTLY_MAX_IMAGE_PIXELS` (100
million by default, as for conversions) is the same error:
`Error: a.png has too many pixels (the limit is 100,000,000)`.
