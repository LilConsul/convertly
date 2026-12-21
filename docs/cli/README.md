# convertly CLI

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-13 | 2026-12-21 | [Denys Shevchenko](https://github.com/LilConsul) |

`convertly` converts files on your own machine, one at a time or whole folders at once. It uses the
same conversion engine as the web app and the API, without a server or Redis.

![A batch conversion](img/batch.gif)

## Install

```sh
uv tool install convertly-cli
convertly completion install    # optional: Tab completion
```

[uv](https://docs.astral.sh/uv/getting-started/installation/) downloads Python when it is missing.
pipx and pip need Python 3.14 or newer to be installed already:

```sh
pipx install convertly-cli
python -m pip install convertly-cli
```

There is no conda package: in a conda environment with Python 3.14 or newer, use the pip command.

Each of them installs every Python package the converters need. Video needs ffmpeg and document conversion uses Pandoc. Convertly
offers to download each program when needed ([`convertly install`](install.md)). The package is `convertly-cli` and the command is
`convertly`; the `convertly` package on PyPI is a different tool.

| Installed with | Upgrade                                            | Uninstall                               |
| -------------- | -------------------------------------------------- | --------------------------------------- |
| uv             | `uv tool upgrade convertly-cli`                    | `uv tool uninstall convertly-cli`       |
| pipx           | `pipx upgrade convertly-cli`                       | `pipx uninstall convertly-cli`          |
| pip            | `python -m pip install --upgrade convertly-cli`    | `python -m pip uninstall convertly-cli` |

Before uninstalling, run `convertly completion uninstall` if you installed Tab completion, and
`convertly integrate uninstall` if you added the [right-click menu](integrate.md): uv, pipx and pip leave
both behind. `convertly uninstall ffmpeg` and `convertly uninstall pandoc` remove the downloaded programs.

### From a clone

```sh
make install-cli          # a global `convertly` command (uv tool, editable)
convertly completion install
```

`make install-cli` installs the command from this checkout, so code changes are live. Rerun it when
dependencies or the entry points in `src/backend/{cli,core}/pyproject.toml` change; `make
uninstall-cli` removes it with its tab completion, right-click menu and downloaded programs. Without a global install, run
it from `src/backend` as `uv run convertly`.

## Commands

| Command                                        | What it does                                                      |
| ---------------------------------------------- | ----------------------------------------------------------------- |
| [`convertly convert`](convert.md)              | convert one file, or many files, globs and folders in a batch     |
| [`convertly clip`](clip.md)                    | convert the copied image and put the result back on the clipboard |
| [`convertly formats`](formats.md)              | list what converts to what, or look up a file, format or converter |
| [`convertly info`](info.md)                    | show what a file is, its details and what it can become           |
| [`convertly compare`](compare.md)              | compare two files: size difference and, for images, similarity    |
| [`convertly benchmark`](benchmark.md)          | measure the WebP optimizer against one fixed quality              |
| [`convertly doctor`](doctor.md)                | check the tools and modules the converters need, and how to install them |
| [`convertly install`](install.md)              | download ffmpeg or Pandoc                     |
| [`convertly uninstall`](uninstall.md)          | delete a program that `install` downloaded                       |
| [`convertly docs`](docs.md)                    | print every format, conversion and option as Markdown             |
| [`convertly completion`](completion.md)        | set up Tab completion for bash, zsh, fish and PowerShell          |
| [`convertly integrate`](integrate.md)          | convert from the right-click menu of Windows Explorer             |
| [`convertly`, `convertly FILE`](wizard.md)     | the wizard, and the target picker when `-t` is left out           |
| `convertly version`                            | print the version, like `convertly --version`                     |

`convert` is the default command: `convertly photo.png -t jpg` is short for
`convertly convert photo.png -t jpg`. On Windows, always type `convertly convert`, never a bare
`convert`: that runs the system's `convert.exe`, a disk tool.

## Common tasks

```sh
convertly photo.png -t jpg                              # convert one file
convertly photo.png -t jpg --resize 1600x1600 --quality 85
convertly "photos/*.png" -t jpg -o out                  # every png in a folder
convertly photos -r -t jpg -o thumbs --resize 320x320   # a folder and its subfolders
convertly photos -r -t jpg -o thumbs --skip-existing    # finish what a run left
convertly photos -r -t jpg --dry-run                    # see what would be written
convertly "https://example.com/photo.png" -t jpg        # download and convert
convertly clip -t png                                   # convert the copied image
convertly clip.mov -t mp4                               # a video; also webm, mkv, gif, mp3, ...
convertly formats photo.png                             # what can this file become?
convertly formats image                                 # the image converter's options
convertly                                               # not sure? the wizard asks
```

## Output modes

Every command prints for a person in a terminal and for a program everywhere else:

| Mode  | When                                                          | What you get                                       |
| ----- | ------------------------------------------------------------- | -------------------------------------------------- |
| rich  | stdout is a terminal                                          | colour, symbols, progress bars, rounded panels     |
| plain | stdout is a pipe or a file, `--no-color`, or `NO_COLOR` set   | the same information in ASCII                      |
| JSON  | `--json`                                                      | one JSON object on stdout, errors included         |
| quiet | `-q` (`convert` and `clip` only)                              | nothing on success, errors on stderr               |

Questions (the wizard, the target picker, PDF passwords, downloading programs) are asked only in a terminal and never with `--json`.

## Exit codes

The same codes for every command, also listed at the end of `convertly --help`:

| Exit | Meaning                                                              |
| ---- | -------------------------------------------------------------------- |
| 0    | done                                                                 |
| 1    | unexpected error                                                     |
| 2    | usage: bad format or option, folder without `-r`, nothing to convert |
| 3    | input problem: missing, unreadable, too large, output exists, or password required or incorrect |
| 4    | other batch failures |
| 5    | a required tool is missing                                           |
| 6    | the conversion failed or timed out                                   |
| 130  | interrupted                                                          |

Each command's page says which of them it uses.

## Getting help

- `convertly --help` lists the commands; `convertly <command> --help` lists a command's flags.
- `convertly FILE -t FORMAT --help` adds the options of the converter for that pair.
- Errors suggest the fix: the formats a file can become, or the flag you probably meant.

## The examples

The examples and recordings on these pages are real runs of convertly 0.1.0 with the image
converter, in a folder that holds:

```text
photo.png              a 2400x1600 png
photos/img_01.png ...  twelve pngs
photos/2025/*.jpg      five jpgs
icons/                 gear.png, home.png, logo.png, arrow.bmp, banner.gif
a.png, A.bmp           two files whose results clash
already.webp           a webp, which convertly reads but cannot write
日本_photo.png         a non-ASCII name
broken.png             not really an image, so it fails
notes.txt              a file no converter reads
.hidden.png, .cache/   hidden, left out of batches
```

Your sizes and times will differ. In a batch, files finish in a different order each run.
