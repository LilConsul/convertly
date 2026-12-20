# convertly-core

The conversion engine behind [convertly](https://github.com/LilConsul/convertly): the formats, the
converters and their options. To convert files from a terminal, install
[convertly-cli](https://pypi.org/project/convertly-cli/) instead.

## Install

Needs Python 3.14 or newer. The libraries each converter needs are extras:

```sh
pip install "convertly-core[all]"      # every converter
pip install "convertly-core[image]"    # Pillow-native image conversions
pip install "convertly-core[image,heif]"  # include HEIC / HEIF
pip install "convertly-core[svg]"      # SVG and SVGZ rendering
pip install "convertly-core[pdf]"      # PDF only
```

### SVG rendering

We use [CairoSVG](https://cairosvg.org/documentation/) because it draws paths directly into
PDFs and renders PNGs with transparency. resvg-py offers a simpler wheel installation but
would require a separate renderer to keep PDFs vector-based. JPEG and optimized WebP use
the same PNG rendering. External files and network resources are ignored. Embed images
as data URLs to include them.

CairoSVG renders in a child process so cancellation and the tool timeout can stop a render
even on a small canvas. Linux workers also apply the configured tool memory and CPU limits.

The Docker workers include Cairo. For local conversions and tests, install the native library
with `apt install libcairo2` on Debian or Ubuntu, or `brew install cairo` on macOS. On Windows,
install Cairo via [MSYS2](https://packages.msys2.org/package/mingw-w64-ucrt-x86_64-cairo)
with `pacman -S mingw-w64-ucrt-x86_64-cairo` and set `CAIROCFFI_DLL_DIRECTORIES` to the
folder containing `libcairo-2.dll` (usually `C:\msys64\ucrt64\bin`).

## Use

```python
from convertly_core import ConvertlyError, convert

try:
    result = convert("photo.png", "jpg", {"quality": 85}, out_dir="out")
except ConvertlyError as err:
    print(err)
else:
    print(result.output)  # out/photo.jpg
```

The format of the input is detected from the file. An existing output is kept unless you pass
`overwrite=True`.

## Learn more

- [Supported formats and options](https://github.com/LilConsul/convertly/blob/master/docs/formats.md)
- [Core architecture](https://github.com/LilConsul/convertly/blob/master/docs/info/core-architecture.md)
- [Adding formats and converters](https://github.com/LilConsul/convertly/blob/master/docs/howto/extend-core.md)
