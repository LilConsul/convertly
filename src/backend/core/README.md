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
pip install "convertly-core[pdf]"      # PDF only
```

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
