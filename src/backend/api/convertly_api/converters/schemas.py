"""Response models of the converter endpoints, and their hrefs."""

from typing import Final, Literal

from pydantic import BaseModel, Field, JsonValue

from convertly_api.common.urls import API_V1

CONVERTERS_HREF: Final = f"{API_V1}/converters"


def converter_href(name: str) -> str:
    return f"{CONVERTERS_HREF}/{name}"


class ConverterOut(BaseModel):
    """A converter: what it reads and writes, which queue runs it and whether a worker can."""

    name: str = Field(description="The converter's name, its id in the API.", examples=["image"])
    label: str = Field(description="A name to show to people.", examples=["Image"])
    categories: list[str] = Field(
        description="Categories of the formats it reads, in family order.", examples=[["image"]]
    )
    sources: list[str] = Field(description="Formats it reads.", examples=[["jpg", "png"]])
    targets: list[str] = Field(description="Formats it writes.", examples=[["jpg", "png"]])
    queue: Literal["fast", "slow"] = Field(
        description="The queue its jobs prefer: `slow` for long or heavy conversions.",
        examples=["fast"],
    )
    available: bool = Field(description="Whether a live worker can run it now.", examples=[True])
    reason: str | None = Field(
        description="Why it is not available, or null when it is.", examples=[None]
    )
    href: str = Field(description="This converter's own URL.", examples=[converter_href("image")])


class ConverterDetailOut(ConverterOut):
    """A converter with the JSON schema of its options."""

    options_schema: dict[str, JsonValue] = Field(
        description="JSON schema of the options a conversion takes (snake_case keys).",
        examples=[{"type": "object", "properties": {"quality": {"type": "integer"}}}],
    )


class ConvertersOut(BaseModel):
    """Every converter, in registration order."""

    converters: list[ConverterOut] = Field(description="All converters.", examples=[[]])
