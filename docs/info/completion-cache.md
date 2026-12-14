# Convertly: tab completion cache

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-10 | 2026-12-10 | [Denys Shevchenko](https://github.com/LilConsul) |

What the CLI stores so Tab can answer without importing the whole app, where the file lives, and what each field means. Read this before changing a command, an option or a converter's options in a way Tab should know about, and before changing `completion/catalog.py`, `completion/cache.py` or `completion/fast.py`.

> [!NOTE]
> The catalog is generated, never written by hand. `catalog.build` writes it from the Click app and the converter registry; `fast.py` reads it. Code is in `src/backend/cli/convertly_cli/completion/`. Design: [`docs/superpowers/specs/2026-12-10-cli-completion-fast-path-design.md`](../superpowers/specs/2026-12-10-cli-completion-fast-path-design.md).

## Contents

1. [How Tab uses it](#1-how-tab-uses-it)
2. [Where the file lives](#2-where-the-file-lives)
3. [When it is written](#3-when-it-is-written)
4. [When it is ignored](#4-when-it-is-ignored)
5. [Top-level fields](#5-top-level-fields)
6. [Commands](#6-commands)
7. [Parameters](#7-parameters)
8. [Changing the schema](#8-changing-the-schema)

## 1. How Tab uses it

The shell runs `convertly` with `_CONVERTLY_COMPLETE` set. `convertly_cli.main` first calls `fast.answer`, which reads the catalog, resolves the words the way Click, `DefaultGroup` and `ConvertCommand` do, and prints the answer. This path imports only the standard library and `convertly_core.formats`, which detects a file's format. When the catalog is missing or unusable, or the line is one the fast path does not model, `fast.answer` returns `None` and the full Click path answers instead, so a bad cache can only make Tab slower, never wrong.

In bash and PowerShell, a word that can only be a path (`./ph`, `sub\`) never reaches convertly at all: the completion script hands it to the shell's own file completion.

## 2. Where the file lives

One file per Python environment, because each venv or tool install can offer different converters:

```
<cache dir>/completion-<schema>-<hash>.json
```

`<schema>` is `SCHEMA` from `cache.py` (now `1`), and `<hash>` is the first 12 hex digits of the SHA-256 of `sys.prefix`.

| Platform | `<cache dir>` |
|:--|:--|
| any, when set | `$CONVERTLY_CACHE_DIR` |
| Windows | `%LOCALAPPDATA%\convertly` |
| macOS | `~/Library/Caches/convertly` |
| Linux, WSL and others | `$XDG_CACHE_HOME/convertly` if that is an absolute path, else `~/.cache/convertly` |

The file is UTF-8 JSON with LF line endings. It is written to a temporary `.completion-*.tmp` file in the same folder and then renamed over the old one, so a reader never sees half a file. CLI tests point `CONVERTLY_CACHE_DIR` at a temporary folder (an autouse fixture in `cli/tests/conftest.py`).

`convertly completion uninstall` deletes every `completion-*.json` and `.completion-*.tmp` in the folder, then the folder itself if it is empty.

## 3. When it is written

`catalog.refresh` builds a fresh catalog, compares it with the stored one and writes only if they differ (a check that costs about 3 ms). It runs:

- at the end of any `convertly` run that loaded the converters (`convert`, `formats`);
- at the end of a Tab the fast path could not answer;
- in `completion show` and `completion install`, so the first Tab after setting completion up is already fast.

Runs that load no converters, such as `version` or `completion uninstall`, never touch it. Any error while refreshing is logged at DEBUG level and ignored.

A code change without a version bump (an editable install) reaches Tab after the next run that refreshes. Tab itself never checks source files.

## 4. When it is ignored

`cache.read` returns `None`, and Tab falls back to the full path, when the file:

- is missing or cannot be read;
- is not valid JSON, or its top level is not an object;
- has a `schema` other than `SCHEMA`;
- has a `version` other than the installed `convertly_core.__version__`.

A file with the right schema and version but a missing key makes `fast.answer` fall back too: it catches every exception. The fallback then refreshes the file.

## 5. Top-level fields

| Field | Type | What it holds | Used for |
|:--|:--|:--|:--|
| `schema` | int | `SCHEMA` at write time | validity check |
| `version` | string | `convertly_core.__version__` at write time | validity check |
| `group_params` | list of [parameters](#7-parameters) | the root group's own options (`--version`, `-h`, `--log-file`, ...) | options before the command |
| `commands` | object: name → [command](#6-commands) | every subcommand, in `list_commands` order | command names and their options |
| `targets` | object: source format → (target → converter) | the targets each source can convert to **right now** (the converter's tools are installed) | `-t <Tab>` when FILE's format is known; the converter name is shown as help |
| `all_targets` | list of strings, sorted | every target of every registered converter | `-t <Tab>` when FILE's format is unknown |
| `pairs` | object: source format → (target → converter) | every registered pair, available or not | finding the converter, and so its extra options, for `FILE -t TARGET` |
| `converters` | object: converter → list of [parameters](#7-parameters) | each converter's own options (`--resize`, `--quality`, ...) | options offered once FILE and TARGET pick a converter |
| `converter_names` | list of strings | registered converter names, registry order | `formats <Tab>` |
| `format_names` | object: name → format | every format name and alias, mapped to its canonical format (`jpeg` → `jpg`) | `--from`, `--to` and `formats` values |
| `categories` | list of strings | format categories (`image`, `audio`, `video`, `document`, `text`) | `formats <Tab>` |

`targets` and `pairs` differ on purpose. Tab offers only targets that work on this machine. A converter whose tool is missing still owns its pair, though, so its options still complete after `-t`, as they do in the full path.

Example, abridged:

```json
{
  "schema": 1,
  "version": "0.1.0",
  "group_params": [{"name": "version", "opts": ["--version"], "value": false, "...": "..."}],
  "commands": {"completion": {...}, "convert": {...}, "formats": {...}, "version": {...}},
  "targets": {"png": {"bmp": "image", "gif": "image", "jpg": "image", "tiff": "image"}},
  "all_targets": ["bmp", "gif", "jpg", "png", "tiff"],
  "pairs": {"png": {"bmp": "image", "gif": "image", "jpg": "image", "png": "image", "tiff": "image"}},
  "converters": {"image": [{"name": "resize", "opts": ["--resize"], "dims": true, "...": "..."}]},
  "converter_names": ["image"],
  "format_names": {"jpg": "jpg", "jpeg": "jpg", "png": "png"},
  "categories": ["image", "audio", "video", "document", "text"]
}
```

## 6. Commands

Each entry in `commands` (and in a group's `subcommands`):

| Field | Type | What it holds |
|:--|:--|:--|
| `help` | string | the command's short help, shown next to its name |
| `hidden` | bool | Click's `hidden`; hidden commands are not offered |
| `params` | list of [parameters](#7-parameters) | its arguments and options, in Click's order, `-h/--help` included |
| `subcommands` | object: name → command | only for groups (`completion`); nested groups make the fast path fall back |

## 7. Parameters

Each parameter, for options and arguments alike:

| Field | Type | What it holds |
|:--|:--|:--|
| `name` | string | Click's parameter name (`output_dir`) |
| `argument` | bool | true for a positional argument |
| `opts` | list of strings | the option's names (`["-o", "--output-dir"]`); empty for an argument |
| `secondary` | list of strings | the "off" names of an on/off flag (`--no-...`) |
| `value` | bool | the option takes a value (not a flag, not a counter) |
| `optional` | bool | the value may be left out (`-t` alone); Click's `_flag_needs_value` |
| `multiple` | bool | the option may be given more than once, so it stays on offer after use |
| `hidden` | bool | hidden options are not offered |
| `nargs` | int | Click's `nargs` |
| `help` | string or null | the option's help, shown next to its name; null for arguments |
| `complete` | string | what the value completes to: see below |
| `choices` | list of strings or null | a `Choice`'s values, as strings |
| `dims` | bool | a dimension option (`--resize 800x600`); a line where one was given falls back, because the shell may have split its value |

`complete` is one of:

| Value | Tab offers | Comes from |
|:--|:--|:--|
| `file` | the shell's file completion | `click.Path` that accepts files |
| `dir` | the shell's folder completion | `click.Path` for folders only |
| `choices` | the matching `choices` | a case-sensitive `click.Choice` of strings |
| `targets` | from `targets` or `all_targets` | the `values.targets` callback |
| `formats` | keys of `format_names` | the `values.format_names_items` callback |
| `categories` | `categories` | the `values.categories` callback |
| `converters` | `converter_names` | the `values.converters` callback |
| `query` | formats, categories and converter names, plus files | the `values.query` callback |
| `none` | nothing | a type with Click's default completion |
| `unknown` | — (the fast path falls back) | anything else: another callback, `click.File`, a case-insensitive or non-string `Choice`, a custom type |

A new completion callback must be added to `_CALLBACKS` in `catalog.py` and answered in `fast.py`; until then it is `unknown` and Tab stays correct but slow.

## 8. Changing the schema

Bump `SCHEMA` in `cache.py` whenever a field is added, removed, renamed or changes meaning. The file name and the validity check both carry the number, so an older catalog is ignored and the next refresh writes a new file next to it.

Then update this page in the same PR, and add lines to `CASES` in `cli/tests/completion/test_fast.py`: every case is checked byte for byte against the full Click path in all four shells.
