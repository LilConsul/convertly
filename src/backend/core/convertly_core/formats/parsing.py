"""Parsers for the structured text formats, shared by detection and the structured converter.

Each raises ValueError for anything that is not valid, whatever its library raises. Imported only
when a file is parsed, so importing the formats stays fast.
"""

import plistlib
from typing import Any, cast
from xml.parsers import expat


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
        raise ValueError(f"not valid YAML: {exc}") from None


def check_xml(text: str) -> None:
    """Check that `text` is well-formed XML.

    Raises:
        ValueError: If it is not.
    """
    try:
        expat.ParserCreate().Parse(text, True)  # noqa: FBT003 - positional only
    except expat.ExpatError as exc:
        raise ValueError(f"not valid XML: {exc}") from None


def parse_plist(data: bytes | str) -> object:
    """Read a property list: bytes for a binary one, text for XML. Dates are aware, in UTC.

    Raises:
        ValueError: If `data` is not a valid property list.
    """
    fmt = plistlib.FMT_BINARY if isinstance(data, bytes) else plistlib.FMT_XML
    try:
        tree: object = plistlib.loads(cast("Any", data), fmt=fmt, aware_datetime=True)
    except (expat.ExpatError, AttributeError, LookupError, TypeError, OverflowError) as exc:
        raise ValueError(f"not a valid property list: {exc}") from None
    if tree is None:  # XML without any property list element; the format has no null
        raise ValueError("not a valid property list: it holds no value")
    return tree
