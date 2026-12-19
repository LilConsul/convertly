# Video conversion with ffmpeg, installed on demand

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Draft | 2026-12-19 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

Issue: [#33](https://github.com/LilConsul/convertly/issues/33).

## Why

Convertly converts images and PDFs, but no video. Video needs ffmpeg, and ffmpeg is the first external program
a converter needs. On Windows in particular, getting it onto PATH by hand is enough work to give up on. Someone
who installed only `convertly-cli` should be able to convert a video by answering one question.

## Goals

- Convert between video containers, to GIF and animated WebP, and extract the soundtrack.
- `convertly clip.mp4 -t webm` works on Windows, macOS and Linux without installing ffmpeg by hand.
- An ffmpeg already on PATH is used, and nothing is downloaded.
- The same converters run in the Docker worker.

## Non-goals

- Audio to audio ([#34](https://github.com/LilConsul/convertly/issues/34)). It will reuse the base from here.
- Copying streams without re-encoding, choosing audio or subtitle tracks, subtitles, HDR tone mapping,
  hardware encoding.
- Installing pandoc or LibreOffice. The `install` command only leaves room for them.

## Anti-goals

- A download nobody agreed to, above all from a script, `--json` or the right-click menu.
- Running a program whose hash we did not check.
- Changing PATH, the registry, or convertly's own Python environment.

## Constraints

- The worker has no route out and a read-only root, so its ffmpeg is part of the image.
- The bundled build has `ffmpeg` but no `ffprobe`, so nothing may depend on `ffprobe`.
- The worker gets ffmpeg from Debian and the CLI may find any version on PATH, so use only long-established flags.
- `register` takes every source × target pair and rejects one that is taken. `gif → gif` belongs to `image` and
  `gif → webp` to `webp`.
- `prlimit --cpu` counts the CPU time of all threads: 300 s with 4 busy cores is about 75 s of real time.

## Approaches

1. **Download a pinned binary into the user's folder** (picked by Denys). The same steps for uv, pipx and pip on
   every OS, no admin rights, and it survives a CLI upgrade. We maintain the version and hashes ourselves and
   need our own way to remove it.
2. Add a package to convertly's environment (`uv tool install --with`, `pipx inject`, `pip install`). The package
   manager owns the files, but there are three paths to support, and on Windows convertly would change its own
   environment while running from it.
3. Run `winget`, `brew` or `apt`. An ordinary system ffmpeg, but Linux needs sudo, an open Windows terminal may
   not see the new PATH, and not everyone has winget or brew.

Considered earlier: ffmpeg as a dependency of every CLI install. It adds 23 to 68 MB for people who never touch
video.

## Design

### Finding ffmpeg

One function in core resolves a program to an absolute path. `Program` (its check and version) and the
converters all use it. The order is:

1. `CONVERTLY_FFMPEG_PATH`, when set. If it points to nothing, that is an error, not a reason to look further.
2. PATH. On Windows the current folder is skipped: `shutil.which` looks there first, and a downloads folder may
   contain somebody else's `ffmpeg.exe`.
3. The copy convertly installed.

The installed copy lives in `convertly/tools/ffmpeg/` under `%LOCALAPPDATA%` on Windows,
`~/Library/Application Support` on macOS and `$XDG_DATA_HOME` (default `~/.local/share`) on Linux. A small JSON
file beside it records its version.

### Installing it

The source is the `imageio-ffmpeg` 0.8.2 wheel on PyPI, which carries a static ffmpeg 9.0.x. A table in the code
holds the URL, size and SHA-256 of the wheel for Windows x64 and ARM64, macOS Intel and Apple Silicon, and Linux
x64 and ARM64 (glibc 2.28+). 32-bit Windows is left out because its build is from 2020. Any other system gets the
package manager hint instead. A script in `.github/scripts/` rewrites the table for a new version.

Steps: download into a temporary folder next to the destination, check size and SHA-256, extract only the ffmpeg
executable, make it executable, run `ffmpeg -version`, then move it into place. A failure or Ctrl+C at any step
leaves the previous state. The download code lives in the CLI; core only knows where to look.

| Command | Effect |
|:--|:--|
| `convertly install` | lists what can be installed and what is there |
| `convertly install ffmpeg` | installs it without asking; if ffmpeg is on PATH, says so and stops |
| `convertly install ffmpeg --force` | installs or replaces our copy anyway |
| `convertly install ffmpeg --remove` | deletes our copy |

`--json` works as in the other commands.

### Asking during a conversion

```
> convertly clip.mp4 -t webm
ffmpeg is needed for video and was not found on PATH.
Download it now (39 MB, GPL build from PyPI)? [Y/n] y
✓ ffmpeg 9.0.2 installed
✓ clip.webm
```

- Asked only when input and output are a terminal, without `--json` or `--quiet`. A batch asks once, before the
  first file.
- Otherwise, and after "no", it fails with `missing_tool` (exit code 5) and names `convertly install ffmpeg`. The
  right-click menu shows the same text in its notification.
- The format picker keeps these targets selectable, marked `needs ffmpeg, 39 MB download`.
- `doctor` shows which ffmpeg is used, and gives `convertly install ffmpeg` as the fix when there is none.
- After an install, the cached requirement checks and the completion cache are refreshed.

### Converters

`converters/media/base.py` has `MediaConverter` (not registered): probing, running, progress and errors. Three
converters use it, so that each shows only options that do something and no pair collides:

| Converter | From | To |
|:--|:--|:--|
| `video` | mp4, mov, m4v, mkv, webm, avi, flv, wmv, mpeg, ts, 3gp, ogv | mp4, webm, mkv, mov, avi, gif, webp |
| `animation` | gif | mp4, webm, mkv, mov, avi |
| `soundtrack` | the sources of `video` | mp3, m4a, ogg, opus, wav, flac |

Encoding:

| Target | Video | Audio |
|:--|:--|:--|
| mp4, mov, mkv | H.264, CRF 23, `yuv420p`, even dimensions; `faststart` for mp4 and mov | AAC |
| webm | VP9, CRF 32 | Opus |
| avi | MPEG-4 Part 2, fixed quality | MP3 |
| gif | two runs, `palettegen` then `paletteuse`; 12 fps, at most 480 px wide | none |
| webp | animated, 15 fps, at most 640 px wide | none |

The first video and first audio stream are used. A video without sound converts normally; `soundtrack` rejects it
with `invalid_input`.

| Option | Applies to | Meaning |
|:--|:--|:--|
| `crf` | mp4, mov, mkv, webm | quality; default per codec |
| `preset` | mp4, mov, mkv, webm | `fast`, `medium` (default) or `slow`, mapped to each encoder's own setting |
| `fps` | `video`, `animation` | output frame rate |
| `resize` | `video`, `animation` | the existing `Resizable`; replaces the gif and webp width cap |
| `start`, `duration` | `video`, `soundtrack` | trim; seconds or `1:30`, `0:01:30.5` |
| `mute` | `video`, to containers with sound | drop the audio |
| `audio_bitrate` | lossy audio | e.g. `192k` |
| `strip_metadata` | all | on by default, as for images: phone videos carry GPS coordinates |

### Formats

New video formats: mov, m4v, avi, flv, wmv, mpeg (alias `mpg`), ts, 3gp, ogv. New audio formats, needed as
outputs: m4a, opus. The near misses need tests:

- mp4, m4v, mov, 3gp and m4a are told apart by their `ftyp` brand. Old mov files have no `ftyp` and start with a
  `moov`, `mdat` or `wide` box.
- ogv, opus and ogg all start with `OggS`. The first page names Theora or Opus; everything else stays ogg.
- ts needs the `0x47` sync byte at several 188-byte steps, not only the first.
- wmv and wma share a signature. Until #34, a wma is detected as wmv and rejected for having no video stream.

### Running ffmpeg

- **Probe:** `ffmpeg -i`, reading duration and streams from its output. This exits non-zero by design, so
  `run_tool` gets a way to accept that.
- **Untrusted input:** the demuxer is forced from the detected format and only the `file` and `pipe` protocols are
  allowed. A playlist posing as a video then cannot read other files or reach the network. Paths are absolute, so
  a name starting with `-` is never an option.
- **Length limit:** `CONVERTLY_MAX_MEDIA_SECONDS`, default 3600, applies to the part that is converted, so a short
  clip of a long film works. When the file does not state its duration, progress is watched and the run stops at
  the limit with `input_too_large`. It never cuts the output silently. `GET /v1/limits` reports it as
  `max_media_duration`.
- **Time limit:** `CONVERTLY_MEDIA_TIMEOUT_SECONDS`, default 900 of real time, and no more than
  `CONVERSION_TIMEOUT_SECONDS` in the services. `run_tool` takes the CPU limit separately, scaled by the threads.
- **Progress:** `-progress pipe:1`, read line by line while the program runs and passed to `report_progress`.
  Timeout and cancel keep killing the whole process tree.
- **Errors:** the last meaningful line of stderr, without paths. An ffmpeg from PATH without a needed encoder gets
  a message that names the encoder and `CONVERTLY_FFMPEG_PATH`.

### Worker

The converters use `queue = "slow"`, and ffmpeg goes into the `slow` stage of the worker image. Threads are capped
so that a 1080p encode fits `WORKER_SLOW_TOOL_MEMORY_LIMIT` (2 GB of address space); `make sandbox-check` gains a
conversion that proves it.

### Tests

- Samples are generated with ffmpeg's `lavfi` test sources, not committed. Without ffmpeg these tests skip with a
  reason; the `[BE] Tests` job installs it.
- Acceptance from the issue: a short mp4 converts to webm, mkv, gif and mp3; `start=2 duration=3` gives about 3 s.
- Installing is tested against a local server: wrong hash, broken download, no build for this system, and every
  case that must not ask.
- Before merging, the whole flow runs by hand on Windows: no ffmpeg, question, download, conversion, removal, and a
  path with spaces and non-Latin letters.

## Delivery

Two PRs: first finding and installing ffmpeg, with no converter using it yet; then the formats, converters, worker
image, `/limits` and docs (`docs/cli/install.md`, `doctor.md`, `extend-core.md`, `.env.example`, `AGENTS.md`).

## Left to the builder

Module names, the exact encoder flags behind each preset, default audio bitrates, the thread cap, and how
`run_tool` streams lines.
