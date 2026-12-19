# convertly docs

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-14 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

`docs` prints a reference of everything this installation can convert, as Markdown: the formats,
every conversion with its converter, and every converter's options. It reads the same catalog as
`formats` and the API, so nothing in it is typed by hand and it never goes stale.

```sh
convertly docs                      # to stdout
convertly docs -o formats.md        # to a file
convertly docs -o formats.md --force
```

[docs/formats.md](../formats.md) is the same reference for everything convertly supports, without the
status column. It is regenerated on commit (`make formats-docs`).

## Options

| Option         | What it does                                  |
| -------------- | --------------------------------------------- |
| `-o, --output FILE` | Write to FILE instead of stdout.         |
| `--force`      | Overwrite the output file if it exists.       |
| `-h, --help`   | Show this message and exit.                   |

Without `--force`, an existing output file is left untouched: the command prints
`Error: FILE already exists (use --force to overwrite)` on stderr and exits with status 3, like
`convert`. An output that cannot be written (a missing folder, no permission) gives
`Error: cannot write FILE: REASON` and status 3 too.

## What it prints

- `# Convertly formats`, then three sections.
- `## Formats`: one row per format with its label, category, extensions, aliases and MIME type.
- `## Conversions`: one row per source and target pair, with the converter and its status. A
  conversion whose tool or module is missing says `unavailable:` and what it needs (see
  [`doctor`](doctor.md)).
- `## Converters`: one table of options per converter, with type, default, range (`[` and `]`
  include a bound, `(` and `)` exclude it), choices and the targets it applies to.

The text has no dates and no machine paths, so two runs on the same machine print the same text.
It does depend on the machine in one way: the status of a conversion follows the tools installed.

## Output modes

`docs` always prints Markdown, so it has no `--json`, and it is plain text in every mode: there is
no colour to turn off, so it takes no `--no-color` either.

## Exit codes

| Exit | When                                  |
| ---- | ------------------------------------- |
| 0    | printed or written                    |
| 3    | the output file exists, no `--force`  |
