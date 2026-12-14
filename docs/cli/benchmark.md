# convertly benchmark

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-14 | 2026-12-14 | [Denys Shevchenko](https://github.com/LilConsul) |

`benchmark` measures what the WebP optimizer behind `convertly photo.png -t webp` gains over
the usual way of converting: picking one quality up front and using it for every image.

```sh
convertly benchmark
```

```text
image        original  ours    mode       fixed   ours SSIM  fixed SSIM
gradient     7.0 kB    882 B   lossy q1   1.3 kB  0.9898     0.9873
noise        787 kB    100 kB  lossy q20  100 kB  0.9702     0.9702
text         4.7 kB    1.7 kB  lossless   9.1 kB  1.0000     0.9969
flat         5.3 kB    1.9 kB  lossless   3.8 kB  1.0000     0.9874
photo-like   125 kB    822 B   lossy q1   1.1 kB  0.9925     0.9932
transparent  5.4 kB    1.8 kB  lossless   4.5 kB  1.0000     0.9992
total                  107 kB             120 kB

10.6% smaller than a fixed quality (20) at the same guaranteed SSIM >= 0.97
```

## What it measures

- **Ours**: each image goes through the optimizer in `auto` mode: the smallest lossy WebP that
  still scores the minimum SSIM, or the lossless one when that is smaller or lossy cannot reach
  it.
- **Fixed**: one quality for the whole set. A fixed setting has no per-image search, so to
  guarantee the same SSIM everywhere it must be the lowest quality at which every image
  reaches it. It starts at the highest quality the per-image search needed and goes up by one
  until all images pass. Every image is encoded lossy with Pillow's default method (4). When
  even quality 100 leaves some image below the bar, the baseline is quality 100 and the
  headline says so instead of claiming the same SSIM, for example
  `5.2% smaller than the fixed quality 100, which misses SSIM >= 0.99 on 2 of 6 images`.
- **Headline**: the saving over the *total* bytes, not an average of per-image percentages, so
  big files weigh more. In the run above `noise` is most of the bytes and nothing can shrink
  noise much, which is why the total gain is modest while small images shrink far more.
  When the optimizer's total is the bigger one, the headline says `X% larger than ...`.

SSIM is the same measure `compare` and `convert --min-ssim` use. The numbers are deterministic
for a Pillow and libwebp version; they can shift a little with another build.

## The built-in set

Six 512x512 images, generated from seed 0: `gradient`, `noise`, `text` (lines and blocks),
`flat` (flat colours with shapes), `photo-like` (blurred noise over a gradient) and
`transparent` (RGBA shapes). The `original` column is each image saved as PNG.

## Your own images

```sh
convertly benchmark photos/ logo.png --min-ssim 0.95
```

| Argument / option | Meaning |
|:--|:--|
| `[PATHS]...` | image files, and the direct image children of folders; other files are skipped with a note (on stderr) |
| `--min-ssim FLOAT` | the SSIM every image must reach, 0.5 to 1.0 (default: 0.97) |
| `--json` | print the result as JSON on stdout |
| `--no-color` | print without colour or escapes |

Only the first frame of an animation is used. The output has no colour. In a terminal it shows
each image's name on stderr as it goes and uses `≥`; piped, with `--no-color` or with `NO_COLOR`
set, it is plain ASCII (`>=`).

## JSON

`--json` prints one object: `min_ssim`, `baseline_quality`, `baseline_passes` (false when no
quality up to 100 brings every image to `min_ssim`), `saved_percent` (negative when ours is
larger), `ours_total`, `baseline_total`, `images` (each with `name`, `original_size`, `ours_size`, `ours_mode`,
`ours_quality`, `ours_ssim`, `baseline_size`, `baseline_ssim`) and `skipped` (file names).

## Errors

No images among the paths, or a path that does not exist, is reported on stderr as
`Error: no images to benchmark` (or `Error: cannot read NAME: no such file or folder`) and the
exit status is 3; with `--json` the output is
`{"error": {"code": "invalid_input", "message": ..., "errors": [], "suggestions": []}}`, the same
shape as `convert`. An image with more pixels than `CONVERTLY_MAX_IMAGE_PIXELS` (100 million by
default, as for conversions) stops the run the same way:
`Error: a.png has too many pixels (the limit is 100,000,000)`. Without Pillow and NumPy (the `image` extra) the exit status is 5.
