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
    SecretStr,
    SerializationInfo,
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


def _dump_password(value: SecretStr, info: SerializationInfo) -> str:
    if (info.context or {}).get("reveal_secrets") is True:
        return value.get_secret_value()
    return str(value)


Password = Annotated[SecretStr, PlainSerializer(_dump_password)]
"""A password masked in representations and dumps unless serialization explicitly reveals it."""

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

FormatName = Annotated[str, AfterValidator(normalize_format)]
"""A format name or alias in any case (" JPEG "), validated to its canonical name ("jpg")."""


class OptionGroup(BaseModel):
    """Base for option mixins: a set of options several converters share."""

    model_config = OPTION_CONFIG


class Resizable(OptionGroup):
    """Adds a ``resize`` option to any converter that mixes it in."""

    resize: Dimensions | None = None
    """Fit within WIDTHxHEIGHT, keeping aspect ratio. Never upscales."""
