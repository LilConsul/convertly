# convertly

A simple way of converting files: pick a file, pick a format, get the result.
See [every supported format and option](docs/formats.md).

convertly comes three ways, all on the same conversion engine:

- **Web app**: upload a file in the browser and download the result. Run it locally with
  [`make up`](#development) and open http://localhost/.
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

The WebP converter finds the smallest file that still looks the same: on the built-in benchmark it is
10.6% smaller than a fixed quality at the same guaranteed SSIM >= 0.97 ([details](docs/cli/benchmark.md)).

## Install

Use whichever installer you have; each one brings everything the converters need:

```sh
uv tool install convertly-cli    # recommended: uv also downloads Python when it is missing
pipx install convertly-cli
pip install convertly-cli        # also inside a virtual or conda environment
```

pipx and pip need Python 3.14 or newer. No uv yet? [Install it](https://docs.astral.sh/uv/getting-started/installation/).
Upgrading, uninstalling and Tab completion are in the [CLI guide](docs/cli/README.md#install).

## Development

To work on convertly, or to run the web app and the API locally, clone this repository. You need
[uv](https://docs.astral.sh/uv/getting-started/installation/), [Bun](https://bun.sh) and, for the local stack,
[Docker](https://docs.docker.com/get-docker/). On Windows, install make with `winget install ezwinports.make`.

```sh
git clone https://github.com/LilConsul/convertly.git
cd convertly
make install-dev    # set up the clone: dependencies, pre-commit hooks, commit template
make up             # start the local Docker stack: the web app and the API on http://localhost/
make install-cli    # the `convertly` command from this clone, to try your changes to the CLI
make help           # every target
```

The [development guide](docs/howto/development.md) covers checks, commits and CI.

## Documentation

| Read                                                       | For                                                       |
| ---------------------------------------------------------- | --------------------------------------------------------- |
| [CLI guide](docs/cli/README.md)                            | every `convertly` command, with examples                  |
| [Supported formats](docs/formats.md)                       | every format, conversion and option                       |
| [Development](docs/howto/development.md)                   | setting up a clone, checks, hooks, commits, CI, Docker    |
| [Deploy with TLS](docs/howto/deploy-tls.md)                | running the production stack over HTTPS                   |
| [Monitoring](docs/howto/monitoring.md)                     | metrics, alerts and the Grafana dashboard                 |
| [Load testing](docs/howto/load-testing.md)                 | simulated visitors for the local stack                    |
| [Release the CLI](docs/howto/release.md)                   | publishing a version to PyPI and GitHub Releases          |
| [How to extend the core](docs/howto/extend-core.md)        | adding formats, converters and options                    |
| [Core architecture](docs/info/core-architecture.md)        | how the conversion engine fits together                   |
| [Browser flow](docs/info/browser-flow.md)                  | how the web app talks to the API                          |
| [Privacy](docs/info/privacy.md)                            | what convertly keeps about files and users, and how long  |
| [`AGENTS.md`](AGENTS.md)                                   | the rules every change follows                            |
