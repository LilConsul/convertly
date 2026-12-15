# convertly

A simple way of converting files: pick a file, pick a format, get the result.

The WebP converter finds the smallest file that still looks the same: on the built-in benchmark it is 10.6% smaller than a fixed quality at the same guaranteed SSIM >= 0.97 ([details](docs/cli/benchmark.md)).

convertly comes three ways, all on the same conversion engine:

- **Web app**: upload a file in the browser and download the result. Run it with `make up` and open
  http://localhost/.
- **HTTP API**: the same conversions for programs, under `/api/v1`. Its schema is
  [`docs/openapi.json`](docs/openapi.json), with interactive docs at http://localhost/api/docs.
- **CLI**: `convertly` converts files on your own machine, one at a time or whole folders at once.

![Converting a folder with the convertly CLI](docs/cli/img/batch.gif)

```sh
convertly photo.png -t jpg                              # one file
convertly photos -r -t jpg -o thumbs --resize 320x320   # a whole folder
convertly formats                                       # what converts to what
convertly                                               # not sure? the wizard asks
```

## Install the CLI

```sh
uv tool install --python 3.14 convertly-cli
```

This works from the first release on; until then, use `make install-cli` below. pipx, pip, upgrading
and uninstalling are in the [CLI guide](docs/cli/README.md#install).

## Get started

To run the web app or work on convertly, clone this repository. You need [uv](https://docs.astral.sh/uv/getting-started/installation/), [Bun](https://bun.sh) and,
for the web app, [Docker](https://docs.docker.com/get-docker/). On Windows, install make with
`winget install ezwinports.make`.

```sh
make install-dev    # dependencies, pre-commit hooks, commit template
make up             # the web app and the API on http://localhost/
make install-cli    # the global `convertly` command, from this clone
make help           # every target
```

## Documentation

| Read                                                       | For                                                       |
| ---------------------------------------------------------- | --------------------------------------------------------- |
| [CLI guide](docs/cli/README.md)                            | every `convertly` command, with examples                  |
| [Development](docs/howto/development.md)                   | setting up a clone, checks, hooks, commits, CI, Docker    |
| [Deploy with TLS](docs/howto/deploy-tls.md)                | running the production stack over HTTPS                   |
| [Release the CLI](docs/howto/release.md)                   | publishing a version to PyPI and GitHub Releases          |
| [How to extend the core](docs/howto/extend-core.md)        | adding formats, converters and options                    |
| [Core architecture](docs/info/core-architecture.md)        | how the conversion engine fits together                   |
| [Browser flow](docs/info/browser-flow.md)                  | how the web app talks to the API                          |
| [Privacy](docs/info/privacy.md)                            | what convertly keeps about files and users, and how long  |
| [`AGENTS.md`](AGENTS.md)                                   | the rules every change follows                            |
