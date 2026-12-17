# convertly

Convert files on your own machine, one at a time or whole folders at once. Nothing is uploaded.

## Install

```sh
uv tool install convertly-cli
```

[uv](https://docs.astral.sh/uv/getting-started/installation/) downloads Python when it is missing.
With Python 3.14 or newer already installed, pipx and pip work too:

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

On Windows, `convertly integrate install` adds
[Convert with Convertly](https://github.com/LilConsul/convertly/blob/master/docs/cli/integrate.md) to the
right-click menu of Explorer.

Every command is explained in the
[CLI guide](https://github.com/LilConsul/convertly/blob/master/docs/cli/README.md).
