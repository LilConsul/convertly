"""Structured data between JSON, YAML, TOML, XML and property lists.

Every file becomes plain Python data (dicts, lists and scalars), is fitted to what the target can
hold, and is written out. What the target cannot hold fails with the key it is at.
"""

import base64
import json
import math
import plistlib
import re
from datetime import date, datetime, time
from typing import TYPE_CHECKING, Annotated, Any, cast, override

from pydantic import AfterValidator, Field, PrivateAttr

from convertly_core.errors import ConversionFailedError, InvalidInputError
from convertly_core.formats import FORMATS, detect_format
from convertly_core.formats.detection import text_encoding
from convertly_core.formats.parsing import parse_plist, parse_yaml
from convertly_core.framework import Converter, Module, register
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import only_for

if TYPE_CHECKING:
    from pathlib import Path

_NAMES = frozenset({"json", "yaml", "toml", "xml", "plist"})
_NO_NULL = {"toml", "plist"}
_HAS_BYTES = {"yaml", "plist"}
_XML_BASED = {"xml", "plist"}

_MIN_LIMIT = 1_000_000
_VALUES_PER_BYTE = 10
_NO_WRAP = 1_000_000_000  # YAML otherwise folds long text at 80 columns

_TEXT_KEY = "#text"
_ITEM = "item"

# https://www.w3.org/TR/xml/#NT-Name and #NT-Char
_NAME_START = (
    r":A-Z_a-z\xC0-\xD6\xD8-\xF6\xF8-\u02FF\u0370-\u037D\u037F-\u1FFF\u200C\u200D\u2070-\u218F"
    r"\u2C00-\u2FEF\u3001-\uD7FF\uF900-\uFDCF\uFDF0-\uFFFD\U00010000-\U000EFFFF"
)
_XML_NAME = re.compile(rf"[{_NAME_START}][{_NAME_START}\-.0-9\xB7\u0300-\u036F\u203F\u2040]*")
_NOT_XML_TEXT = re.compile(r"[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")


def _check_name(value: str) -> str:
    if not _XML_NAME.fullmatch(value):
        raise ValueError("must be a valid XML element name, such as root")
    return value


def _cannot_hold(target: str, what: str, path: str) -> ConversionFailedError:
    where = path or "the top level"
    return ConversionFailedError(f"{FORMATS[target].label} cannot hold {what} (at {where})")


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


class _Fitter:
    """Copies data into what `target` can hold: text keys, and scalars the format has."""

    def __init__(self, target: str, *, sort_keys: bool, limit: int) -> None:
        self._target = target
        self._sort_keys = sort_keys
        self._limit = limit
        self._count = 0

    def fit(self, value: object, path: str = "") -> object:
        # YAML aliases and binary plists can repeat one value, so a tiny file may hold billions.
        self._count += 1
        if self._count > self._limit:
            raise InvalidInputError("The file expands to too much data")
        if isinstance(value, dict):
            return self._table(value, path)
        if isinstance(value, set):
            value = sorted(value, key=str)  # YAML's !!set, in an order that does not change
        if isinstance(value, list | tuple):
            return [self.fit(v, f"{path}[{i}]") for i, v in enumerate(value)]
        return self._scalar(value, path)

    def _table(self, value: dict[Any, object], path: str) -> dict[str, object]:
        table: dict[str, object] = {}
        for raw, child in value.items():
            key = self._key(raw, path)
            at = _join(path, key)
            if key in table:
                raise ConversionFailedError(f"Two keys have the same text: {at}")
            self._check_text(key, at)
            table[key] = self.fit(child, at)
        return dict(sorted(table.items())) if self._sort_keys else table

    def _key(self, key: object, path: str) -> str:
        """YAML keys may be any scalar; the other formats only have text."""
        match key:
            case str():
                return key
            case None:
                return "null"
            case bool():
                return str(key).lower()
            case int() | float():
                return str(key)
            case date() | time():
                return key.isoformat()
            case _:
                raise _cannot_hold(self._target, f"a {type(key).__name__} as a key", path)

    def _scalar(self, value: object, path: str) -> object:
        match value:
            case None if self._target in _NO_NULL:
                raise _cannot_hold(self._target, "null", path)
            case float() if self._target == "json" and not math.isfinite(value):
                raise _cannot_hold(self._target, str(value), path)
            case str():
                self._check_text(value, path)
                return value
            case None | bool() | int() | float():
                return value
            case bytes():
                return value if self._target in _HAS_BYTES else base64.b64encode(value).decode()
            case date() | time():  # a datetime is a date
                return value if self._has_type_of(value) else value.isoformat()
            case _:
                raise _cannot_hold(self._target, f"a {type(value).__name__}", path)

    def _has_type_of(self, value: date | time) -> bool:
        match self._target:
            case "toml":
                return True
            case "yaml":
                return isinstance(value, date)
            case "plist":  # only moments in UTC, in whole seconds
                return isinstance(value, datetime) and bool(value.tzinfo) and not value.microsecond
            case _:
                return False

    def _check_text(self, text: str, path: str) -> None:
        if self._target in _XML_BASED and _NOT_XML_TEXT.search(text):
            raise _cannot_hold(self._target, "control characters", path)


class _XmlTree:
    """Shapes fitted data for `xmltodict.unparse`, which writes attributes as ``@name``."""

    def __init__(self, root: str, prefix: str) -> None:
        self._root = root
        self._prefix = prefix

    def document(self, tree: object) -> dict[str, object]:
        """`tree` under one root: its own only key when that can be an element, else `root`."""
        if isinstance(tree, dict) and len(tree) == 1:
            ((key, value),) = tree.items()
            if not isinstance(value, list) and key != _TEXT_KEY and not self._is_attribute(key):
                return {self._name(key, key): self._element(value, key)}
        if isinstance(tree, list):
            tree = {_ITEM: tree}
        return {self._root: self._element(tree, "")}

    def _is_attribute(self, key: str) -> bool:
        return key.startswith(self._prefix)

    def _element(self, value: object, path: str) -> object:
        if isinstance(value, dict):
            return dict(self._child(str(k), v, _join(path, str(k))) for k, v in value.items())
        if isinstance(value, list):
            if not value:
                return None  # an empty element, so that the key is not lost
            # A list directly in a list has no name of its own.
            return [
                self._element({_ITEM: v} if isinstance(v, list) else v, f"{path}[{i}]")
                for i, v in enumerate(value)
            ]
        return _xml_text(value)

    def _child(self, key: str, value: object, path: str) -> tuple[str, object]:
        is_attribute = self._is_attribute(key)
        if not is_attribute and key != _TEXT_KEY:
            return self._name(key, path), self._element(value, path)
        if isinstance(value, dict | list):
            raise _cannot_hold("xml", "a list or table in an attribute or text", path)
        text = _xml_text(value) or ""
        if not is_attribute:
            return key, text
        return f"@{self._name(key.removeprefix(self._prefix), path)}", text

    def _name(self, name: str, path: str) -> str:
        if not _XML_NAME.fullmatch(name):
            raise _cannot_hold("xml", f"the name {name!r}", path)
        return name


def _xml_text(value: object) -> str | None:
    if value is None:
        return None
    return str(value).lower() if isinstance(value, bool) else str(value)


@register
class StructuredDataConverter(Converter):
    """Convert nested data between JSON, YAML, TOML, XML and Apple property lists.

    Comments are not kept. What the target cannot hold, such as null in TOML, fails with the key
    it is at. Dates and binary data become text where the target has no such type. XML has only
    text, so numbers read from it are text.
    """

    name = "structured"
    label = "Structured data"
    sources = _NAMES
    targets = _NAMES
    requires = (
        Module("yaml", extra="structured", package="PyYAML"),
        Module("tomli_w", extra="structured", package="tomli-w"),
        Module("xmltodict", extra="structured"),
    )

    indent: Annotated[int, Field(ge=1, le=8)] = Field(
        2, json_schema_extra=only_for("json", "yaml", "toml", "xml")
    )
    """Spaces per level."""

    sort_keys: bool = False
    """Sort the keys of every table."""

    root: Annotated[str, AfterValidator(_check_name)] = Field(
        "root", json_schema_extra=only_for("xml")
    )
    """Root element, added when the data does not have a single top-level key of its own."""

    attribute_prefix: Annotated[str, Field(pattern=r"^[^#\s]+$")] = "@"
    """What marks a key as an XML attribute. Only matters when converting from or to XML."""

    _source: str | None = PrivateAttr(default=None)

    @override
    def model_post_init(self, context: Any, /) -> None:
        # A stored file has no extension to tell the text formats apart by.
        self._source = (context or {}).get("source")

    @override
    def _convert(self, src: Path, target: str, work_dir: Path) -> ConverterOutput:
        self.report_progress(0.1, "read")
        data = src.read_bytes()
        limit = max(_MIN_LIMIT, _VALUES_PER_BYTE * len(data))
        fitter = _Fitter(target, sort_keys=self.sort_keys, limit=limit)
        try:
            tree = fitter.fit(self._read(data, self._source or detect_format(src)))
            self.report_progress(0.6, "write")
            written = self._write(tree, target)
        except RecursionError:
            raise InvalidInputError(f"{src.name} is nested too deeply") from None
        out = work_dir / f"{src.stem}.{target}"
        out.write_bytes(written)
        return ConverterOutput(files=[out])

    def _read(self, data: bytes, source: str) -> object:
        try:
            if source == "plist" and data.startswith(b"bplist"):
                return parse_plist(data)
            return self._parse(data.decode(text_encoding(data)), source)
        except ValueError as exc:
            raise InvalidInputError(
                f"Cannot read the {FORMATS[source].label} file: {exc}"
            ) from None

    def _parse(self, text: str, source: str) -> object:
        match source:
            case "json":
                return json.loads(text)
            case "yaml":
                documents = parse_yaml(text)
                if len(documents) > 1:
                    raise InvalidInputError(
                        f"The file holds {len(documents)} YAML documents; convert them one by one"
                    )
                return documents[0] if documents else None
            case "toml":
                import tomllib

                return tomllib.loads(text)
            case "xml":
                import xmltodict

                return xmltodict.parse(text, attr_prefix=self.attribute_prefix)
            case _:
                return parse_plist(text)

    def _write(self, tree: object, target: str) -> bytes:
        match target:
            case "json":
                text = json.dumps(tree, ensure_ascii=False, indent=self.indent) + "\n"
            case "yaml":
                text = self._yaml(tree)
            case "toml":
                import tomli_w

                if not isinstance(tree, dict):
                    raise ConversionFailedError("TOML needs a table (key = value) at the top level")
                text = tomli_w.dumps(tree, indent=self.indent)
            case "xml":
                text = self._xml(tree)
            case _:
                return plistlib.dumps(cast("Any", tree), sort_keys=False, aware_datetime=True)
        return text.encode()

    def _xml(self, tree: object) -> str:
        import xmltodict

        text: object = xmltodict.unparse(
            _XmlTree(self.root, self.attribute_prefix).document(tree),
            pretty=True,
            indent=" " * self.indent,
            short_empty_elements=True,
        )
        return str(text).rstrip("\n") + "\n"

    def _yaml(self, tree: object) -> str:
        import yaml

        text: object = yaml.dump(
            tree,
            Dumper=getattr(yaml, "CSafeDumper", yaml.SafeDumper),
            allow_unicode=True,
            default_flow_style=False,
            indent=self.indent,
            sort_keys=False,
            width=_NO_WRAP,
        )
        return str(text)
