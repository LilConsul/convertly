"""The public catalog shape: what `convertly formats --json` prints and the API returns.

Only the models live here; `catalog` builds them. Change them as an API change.
"""

from typing import Literal

from pydantic import BaseModel, Field, JsonValue


class TargetInfo(BaseModel):
    """A format one source converts to."""

    format: str = Field(description='Canonical target format, e.g. "jpg".', examples=["webp"])
    label: str = Field(
        description='Display name of the target format, e.g. "JPEG".', examples=["WebP"]
    )
    converter: str = Field(
        description='Converter that does the conversion, e.g. "image".', examples=["image"]
    )
    available: bool = Field(description="Whether the conversion can run now.", examples=[True])
    reason: str | None = Field(
        description="What is missing when it cannot run; null otherwise.", examples=[None]
    )


class FormatRow(BaseModel):
    """One source format and everything it converts to."""

    format: str = Field(description='Canonical source format, e.g. "jpg".', examples=["png"])
    label: str = Field(
        description='Display name in its official spelling, e.g. "JPEG".', examples=["PNG"]
    )
    category: str = Field(description='What kind of file it is, e.g. "image".', examples=["image"])
    aliases: list[str] = Field(
        description='Other names accepted for it, e.g. ["jpeg"].', examples=[[]]
    )
    extensions: list[str] = Field(
        description='File extensions, with the dot, e.g. [".jpg"].', examples=[[".png"]]
    )
    mime: str = Field(description='MIME type, e.g. "image/jpeg".', examples=["image/png"])
    targets: list[TargetInfo] = Field(
        description="Formats it converts to (itself included), available first, then by name."
    )


class CategoryInfo(BaseModel):
    """A kind of file that formats are grouped by."""

    name: str = Field(description='Category key, e.g. "image".', examples=["image"])
    label: str = Field(description='Display name, e.g. "Image".', examples=["Image"])


type OptionType = Literal["integer", "number", "boolean", "choice", "text"]


class ChoiceInfo(BaseModel):
    """One allowed value of a choice option."""

    value: str = Field(description='The value to send, e.g. "high_quality".', examples=["fast"])
    label: str = Field(description='Display name, e.g. "High quality".', examples=["Fast"])


class OptionInfo(BaseModel):
    """One converter option: what a form field or a CLI flag needs to know about it."""

    name: str = Field(
        description='Field name, the key in a conversion\'s options: "min_ssim".',
        examples=["quality"],
    )
    label: str = Field(description='Display name, e.g. "Min SSIM".', examples=["Quality"])
    type: OptionType = Field(
        description="Kind of value; text is validated by the converter.", examples=["integer"]
    )
    default: JsonValue = Field(description="Default value; null when there is none.", examples=[80])
    has_default: bool = Field(
        description="False when leaving the option out means no value.", examples=[True]
    )
    minimum: float | None = Field(description="Lower bound, if any.", examples=[1])
    maximum: float | None = Field(description="Upper bound, if any.", examples=[100])
    exclusive_minimum: bool = Field(
        description="The lower bound itself is not allowed.", examples=[False]
    )
    exclusive_maximum: bool = Field(
        description="The upper bound itself is not allowed.", examples=[False]
    )
    choices: list[ChoiceInfo] | None = Field(
        description="Allowed values of a choice option, each with its label; null otherwise.",
        examples=[None],
    )
    description: str = Field(description="What the option does.", examples=["Compression quality."])
    targets: list[str] | None = Field(
        default=None,
        description='Targets it applies to, e.g. ["jpg"]; null when it applies to every target.',
        examples=[["webp"]],
    )


class ConverterInfo(BaseModel):
    """A converter and its options."""

    name: str = Field(description='Converter name, e.g. "image".', examples=["image"])
    label: str = Field(description='Display name, e.g. "Image".', examples=["Image"])
    categories: list[str] = Field(
        description="Categories of the formats it reads.", examples=[["image"]]
    )
    options: list[OptionInfo] = Field(description="Its options, in declaration order.")


class Catalog(BaseModel):
    """Every registered conversion and every converter's options."""

    categories: list[CategoryInfo] = Field(
        description="Every category, in the order formats are grouped by."
    )
    formats: list[FormatRow] = Field(description="One row per source format.")
    converters: list[ConverterInfo] = Field(description="Every registered converter.")
