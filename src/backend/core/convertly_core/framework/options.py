"""Converter options: shared config, reusable validated types, and option mixins.

Every type accepts both the raw CLI string and the already-typed value (API JSON).
"""

import re
from typing import TYPE_CHECKING, Annotated

from pydantic import (
    AfterValidator,
    AliasGenerator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    PlainSerializer,
    PositiveInt,
    WithJsonSchema,
)

from convertly_core.core_settings import HIGHEST_MIN_SSIM, LOWEST_MIN_SSIM
from convertly_core.formats import normalize_format

if TYPE_CHECKING:
    from collections.abc import Mapping

_ACRONYMS = {"ssim", "dpi", "fps", "crf"}


def kebab(name: str) -> str:
    """Field name -> CLI/alias spelling: min_ssim -> min-ssim."""
    return name.replace("_", "-")


def sentence_case(text: str) -> str:
    """Display label from a key: strip_metadata -> "Strip metadata", min_ssim -> "Min SSIM".

    Words split on ``_``; the first is capitalized, the rest lowercase, acronyms upper.
    """
    words = [w.lower() for w in text.split("_")]
    return " ".join(
        w.upper() if w in _ACRONYMS else w.capitalize() if i == 0 else w
        for i, w in enumerate(words)
    )


def nice_title(field_name: str, _info: object) -> str:
    """Form label for a field (its JSON-schema title): min_ssim -> "Min SSIM"."""
    return sentence_case(field_name)


OPTION_CONFIG = ConfigDict(
    frozen=True,
    extra="forbid",
    validate_default=True,
    defer_build=True,
    use_attribute_docstrings=True,
    alias_generator=AliasGenerator(validation_alias=kebab),
    validate_by_name=True,
    validate_by_alias=True,
    field_title_generator=nice_title,
)

DIMS_SEPARATORS = "xX*/\u00d7,;:"
"""What may stand between width and height: x X * / , ; : and the multiplication sign (U+00D7)."""

# Two numbers with a separator or just spaces between them; one number alone is a square.
# Shared by the parser and the JSON schema; the CLI also uses it to find dimension options.
DIMS_PATTERN = rf"^\s*(-?\d+)(?:(?:\s*[{re.escape(DIMS_SEPARATORS)}]\s*|\s+)(-?\d+))?\s*$"
_DIMS_RE = re.compile(DIMS_PATTERN)


def parse_dims(v: object) -> object:
    """Read typed dimensions: '800x600', '800*600', '800 600', '800,600' -> (800, 600).

    One number is a square: '80' -> (80, 80). Non-strings pass through to normal validation.
    """
    if not isinstance(v, str):
        return v
    m = _DIMS_RE.match(v)
    if not m:
        raise ValueError("expected WIDTHxHEIGHT (800x600, 800*600 or 800 600), or one number")
    width = int(m[1])
    return width, int(m[2]) if m[2] is not None else width


TARGETS_KEY = "targets"


def only_for(*targets: str) -> dict[str, JsonValue]:
    """Field metadata for an option that applies only to some targets.

    Use as `Field(..., json_schema_extra=only_for("jpg"))`. The schema then lists the targets,
    so forms and prompts can leave the option out, and a value given for another target is
    rejected when the converter is built for a conversion.
    """
    listed: list[JsonValue] = [*sorted(targets)]
    return {TARGETS_KEY: listed}


CHOICE_LABELS_KEY = "choice_labels"


def choice_labels(labels: Mapping[str, str]) -> dict[str, JsonValue]:
    """Field metadata naming the display labels of some choice values.

    Use as `Field(..., json_schema_extra=choice_labels({"fast": "Fast (lower quality)"}))`, or
    merged with `only_for` as ``json_schema_extra={**only_for("jpg"), **choice_labels({...})}``.
    Values left out get `sentence_case` of the value. A key that is not one of the option's
    values is rejected when the catalog is built.
    """
    named: dict[str, JsonValue] = {**labels}
    return {CHOICE_LABELS_KEY: named}


Quality = Annotated[int, Field(ge=1, le=100)]


Ssim = Annotated[float, Field(ge=LOWEST_MIN_SSIM, le=HIGHEST_MIN_SSIM)]
"""Structural similarity to the original, 0.5 to 1.0 (1.0 is identical)."""

Dimensions = Annotated[
    tuple[PositiveInt, PositiveInt],
    BeforeValidator(parse_dims),
    PlainSerializer(lambda v: f"{v[0]}x{v[1]}", return_type=str),
    WithJsonSchema(
        {
            "type": "string",
            "pattern": DIMS_PATTERN,
            "examples": ["800x600"],
        }
    ),
]

# Seconds, or [hours:]minutes:seconds; every part may have more digits than a clock shows.
TIMESTAMP_PATTERN = r"^\s*(?:(?:\d+:)?\d+:)?\d+(?:\.\d+)?\s*$"
_SIXTY = 60


def parse_timestamp(v: object) -> object:
    """Read a typed time: '90', '2.5', '1:30' or '0:01:30.5' -> seconds."""
    if not isinstance(v, str):
        return v
    if not re.match(TIMESTAMP_PATTERN, v):
        raise ValueError("expected seconds (90 or 2.5) or a time (1:30 or 0:01:30.5)")
    seconds = 0.0
    first, *rest = v.strip().split(":")
    if any(float(part) >= _SIXTY for part in rest):
        raise ValueError("minutes and seconds after a colon must be below 60")
    for part in (first, *rest):
        seconds = seconds * _SIXTY + float(part)
    return seconds


Timestamp = Annotated[
    float,
    BeforeValidator(parse_timestamp),
    Field(ge=0, allow_inf_nan=False),
    PlainSerializer(lambda v: f"{v:.3f}".rstrip("0").rstrip("."), return_type=str),
    WithJsonSchema({"type": "string", "pattern": TIMESTAMP_PATTERN, "examples": ["1:30"]}),
]
"""A time in a file, in seconds: 2, "2.5", "1:30" or "0:01:30.5"."""

BITRATE_PATTERN = r"^\s*\d+[kK]?\s*$"


def parse_bitrate(v: object) -> object:
    """Read a typed bitrate: '192' or '192k' -> 192."""
    if not isinstance(v, str):
        return v
    if not re.match(BITRATE_PATTERN, v):
        raise ValueError("expected kilobits per second, such as 192k")
    return int(v.strip().lower().removesuffix("k"))


Bitrate = Annotated[
    int,
    BeforeValidator(parse_bitrate),
    Field(ge=32, le=512),
    PlainSerializer(lambda v: f"{v}k", return_type=str),
    WithJsonSchema({"type": "string", "pattern": BITRATE_PATTERN, "examples": ["192k"]}),
]
"""An audio bitrate in kbit/s, 32 to 512: 192 or "192k"."""


_PAGE_SPAN = r"[1-9][0-9]*(?:-[1-9][0-9]*)?"
_PAGES_PATTERN = rf"^\s*{_PAGE_SPAN}(?:\s*,\s*{_PAGE_SPAN})*\s*$"


def parse_pages(value: object) -> list[tuple[int, int]]:
    """Keep spans compact until the document's page count is known."""
    if not isinstance(value, str) or not re.fullmatch(_PAGES_PATTERN, value):
        raise ValueError("Expected page numbers or ranges such as 1-3,5")
    spans = []
    for part in value.split(","):
        first, _, last = part.strip().partition("-")
        start, end = int(first), int(last or first)
        if start > end:
            raise ValueError("Page ranges must be ascending")
        spans.append((start, end))
    return spans


def _format_pages(spans: list[tuple[int, int]]) -> str:
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in spans)


PageRange = Annotated[
    list[tuple[int, int]],
    Field(fail_fast=True),
    BeforeValidator(parse_pages),
    PlainSerializer(_format_pages, return_type=str),
    WithJsonSchema({"type": "string", "pattern": _PAGES_PATTERN, "examples": ["1-3,5"]}),
]


FormatName = Annotated[str, AfterValidator(normalize_format)]
"""A format name or alias in any case (" JPEG "), validated to its canonical name ("jpg")."""


class OptionGroup(BaseModel):
    """Base for option mixins: a set of options several converters share."""

    model_config = OPTION_CONFIG


class Resizable(OptionGroup):
    """Adds a ``resize`` option to any converter that mixes it in."""

    resize: Dimensions | None = None
    """Fit within WIDTHxHEIGHT, keeping aspect ratio. Never upscales."""


class StripMetadata(OptionGroup):
    """Adds a ``strip_metadata`` option, on by default, to converters that write images."""

    strip_metadata: bool = True
    """Remove EXIF (camera, GPS), comments and other metadata. The colour profile is kept."""
