# convertly

Convert files on your own machine, one at a time or whole folders at once. Nothing is uploaded.

## Install

```sh
uv tool install --python 3.14 convertly-cli
```

[uv](https://docs.astral.sh/uv/getting-started/installation/) downloads Python 3.14 when it is missing.
Keep `--python 3.14`: without it uv may use a newer Python, which convertly does not support yet.
With Python 3.14 already installed, pipx and pip work too:

```sh
pipx install convertly-cli
pip install convertly-cli
```

The package is `convertly-cli` and the command is `convertly`. The `convertly` package on PyPI is a
different tool.

## Use

```sh
convertly photo.png -t jpg                              # one file
convertly photos -r -t jpg -o thumbs --resize 320x320   # a whole folder
convertly formats                                       # what converts to what
convertly                                               # not sure? the wizard asks
```

Every command is explained in the
[CLI guide](https://github.com/LilConsul/convertly/blob/master/docs/cli/README.md).
