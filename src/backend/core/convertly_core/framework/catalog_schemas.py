"""The public catalog shape: what `convertly formats --json` prints and the API returns.

Only the models live here; `catalog` builds them. Change them as an API change.
"""

from typing import Literal

from pydantic import BaseModel, Field, JsonValue


class TargetInfo(BaseModel):
    """A format one source converts to."""

    format: str = Field(description='Canonical target format, e.g. "jpg".')
    converter: str = Field(description='Converter that does the conversion, e.g. "image".')
    available: bool = Field(description="Whether the conversion can run now.")
    reason: str | None = Field(description="What is missing when it cannot run; null otherwise.")


class FormatRow(BaseModel):
    """One source format and everything it converts to."""

    format: str = Field(description='Canonical source format, e.g. "jpg".')
    category: str = Field(description='What kind of file it is, e.g. "image".')
    aliases: list[str] = Field(description='Other names accepted for it, e.g. ["jpeg"].')
    extensions: list[str] = Field(description='File extensions, with the dot, e.g. [".jpg"].')
    mime: str = Field(description='MIME type, e.g. "image/jpeg".')
    targets: list[TargetInfo] = Field(
        description="Formats it converts to (itself included), available first, then by name."
    )


type OptionType = Literal["integer", "number", "boolean", "choice", "text"]


class OptionInfo(BaseModel):
    """One converter option: what a form field or a CLI flag needs to know about it."""

    name: str = Field(description='Field name, the key in a conversion\'s options: "min_ssim".')
    type: OptionType = Field(description="Kind of value; text is validated by the converter.")
    default: JsonValue = Field(description="Default value; null when there is none.")
    has_default: bool = Field(description="False when leaving the option out means no value.")
    minimum: float | None = Field(description="Lower bound, if any.")
    maximum: float | None = Field(description="Upper bound, if any.")
    exclusive_minimum: bool = Field(description="The lower bound itself is not allowed.")
    exclusive_maximum: bool = Field(description="The upper bound itself is not allowed.")
    choices: list[str] | None = Field(description="Allowed values of a choice option.")
    description: str = Field(description="What the option does.")
    targets: list[str] | None = Field(
        default=None,
        description='Targets it applies to, e.g. ["jpg"]; null when it applies to every target.',
    )


class ConverterInfo(BaseModel):
    """A converter and its options."""

    name: str = Field(description='Converter name, e.g. "image".')
    categories: list[str] = Field(description="Categories of the formats it reads.")
    options: list[OptionInfo] = Field(description="Its options, in declaration order.")


class Catalog(BaseModel):
    """Every registered conversion and every converter's options."""

    formats: list[FormatRow] = Field(description="One row per source format.")
    converters: list[ConverterInfo] = Field(description="Every registered converter.")
