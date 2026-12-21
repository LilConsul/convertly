"""Parsers for the structured text formats, shared by detection and the structured converter.

Each raises ValueError for anything that is not valid, whatever its library raises. Imported only
when a file is parsed, so importing the formats stays fast.
"""

import plistlib
import re
from typing import Any, cast
from xml.parsers import expat

_XML_ENCODING = re.compile(r"""^(\s*<\?xml\b[^>]*?)\s+encoding\s*=\s*(?:"[^"]*"|'[^']*')""")


def parse_yaml(text: str) -> list[object]:
    """Read every YAML document in `text`, building plain data only, never Python objects.

    Raises:
        ValueError: If `text` is not valid YAML, or a tag asks for anything but plain data.
        ModuleNotFoundError: If PyYAML is not installed.
    """
    import yaml

    # libyaml is several times faster, and limits how deep a file may nest.
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        return list(yaml.load_all(text, Loader=loader))
    except (yaml.YAMLError, ArithmeticError, AttributeError, LookupError, TypeError) as exc:
        # PyYAML lets the last four out for a bad value behind a tag, such as `!!bool x`.
        detail = str(exc).replace('in "<unicode string>",', "at")
        raise ValueError(detail) from None


def check_xml(text: str, *, roots: tuple[str, ...] = ()) -> None:
    """Check well-formed XML, optionally matching a root name or "namespace name".

    Raises:
        ValueError: If parsing fails or the root is unexpected.
    """
    parser = expat.ParserCreate(namespace_separator=" " if roots else None)

    def check_root(name: str, _attrs: dict[str, str]) -> None:
        if name not in roots:
            raise ValueError(f"Expected an <{roots[0]}> root element")
        parser.StartElementHandler = None

    if roots:
        parser.StartElementHandler = check_root
    try:
        parser.Parse(text, True)  # noqa: FBT003 - positional only
    except expat.ExpatError as exc:
        raise ValueError(str(exc)) from None


def parse_plist(data: bytes | str) -> object:
    """Read a property list: bytes for a binary one, text for XML. Dates are aware, in UTC.

    Raises:
        ValueError: If `data` is not a valid property list.
    """
    fmt = plistlib.FMT_BINARY
    if isinstance(data, str):
        fmt = plistlib.FMT_XML
        # plistlib encodes text as UTF-8 and then believes the encoding the file names.
        data = _XML_ENCODING.sub(r"\1", data)
    try:
        tree: object = plistlib.loads(cast("Any", data), fmt=fmt, aware_datetime=True)
    except (expat.ExpatError, AttributeError, LookupError, TypeError, OverflowError) as exc:
        raise ValueError(str(exc) or "malformed content") from None
    if tree is None:  # XML without any property list element; the format has no null
        raise ValueError("it holds no value")
    return tree
