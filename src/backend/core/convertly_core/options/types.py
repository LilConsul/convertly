"""Reusable annotated option types. Validation lives here so converter fields stay one line.

Every parser accepts both the raw CLI string and the already-typed value (API JSON).
"""

import re
from typing import Annotated

from pydantic import (
    AfterValidator,
    BeforeValidator,
    Field,
    PlainSerializer,
    PositiveInt,
    SecretStr,
    SerializationInfo,
    WithJsonSchema,
)
from pydantic.experimental.pipeline import validate_as

from convertly_core.formats import normalize_format
from convertly_core.settings import get_settings

_DIMS_RE = re.compile(r"^\s*(-?\d+)\s*[xX]\s*(-?\d+)\s*$")


def parse_dims(v: object) -> object:
    """'800x600' -> (800, 600). Non-strings pass through for normal validation."""
    if not isinstance(v, str):
        return v
    m = _DIMS_RE.match(v)
    if not m:
        raise ValueError("expected WIDTHxHEIGHT, e.g. 800x600")
    return int(m[1]), int(m[2])


def _page_limit(page: int) -> None:
    limit = get_settings().max_pdf_pages
    if page > limit:
        raise ValueError(f"page {page} is beyond the limit of {limit} pages")


def parse_pages(v: object) -> object:
    """'1-3,5' -> [1, 2, 3, 5] (sorted, unique). An int becomes [int]; lists pass through.

    Page numbers above `settings.max_pdf_pages` are rejected before any range is expanded,
    so "1-2000000000" fails at once instead of filling memory.
    """
    if isinstance(v, int) and not isinstance(v, bool):
        return [v]
    if not isinstance(v, str):
        return v
    pages: set[int] = set()
    for part in v.split(","):
        part = part.strip()
        if not part:
            raise ValueError("expected pages like 1-3,5")
        lo, sep, hi = part.partition("-")
        try:
            start = int(lo)
            end = int(hi) if sep else start
        except ValueError:
            raise ValueError(f"not a page number: {part!r}") from None
        if end < start:
            raise ValueError(f"reversed page range: {part!r}")
        _page_limit(end)
        pages.update(range(start, end + 1))
    return sorted(pages)


def check_page_limit(pages: list[int]) -> list[int]:
    """Reject typed page lists (API JSON) that go beyond `settings.max_pdf_pages`."""
    if pages:
        _page_limit(max(pages))
    return pages


def format_pages(pages: list[int]) -> str:
    """[1, 2, 3, 5] -> '1-3,5'."""
    parts: list[str] = []
    ordered = sorted(set(pages))
    i = 0
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and ordered[j + 1] == ordered[j] + 1:
            j += 1
        parts.append(str(ordered[i]) if i == j else f"{ordered[i]}-{ordered[j]}")
        i = j + 1
    return ",".join(parts)


def dump_secret(value: SecretStr, info: SerializationInfo) -> str:
    """Hidden by default; revealed only when the dump context asks for it (queue hand-off)."""
    if (info.context or {}).get("reveal_secrets") is True:
        return value.get_secret_value()
    return str(value)


Quality = Annotated[int, Field(ge=1, le=100)]
Ssim = Annotated[float, Field(ge=0.5, le=1.0)]
Bitrate = Annotated[str, Field(pattern=r"^\d+k$")]

Dimensions = Annotated[
    tuple[PositiveInt, PositiveInt],
    BeforeValidator(parse_dims),
    PlainSerializer(lambda v: f"{v[0]}x{v[1]}", return_type=str),
    WithJsonSchema({"type": "string", "pattern": r"^\d+[xX]\d+$", "examples": ["800x600"]}),
]

PageRange = Annotated[
    list[PositiveInt],
    Field(min_length=1, fail_fast=True),  # must precede the validator to bind to the list
    BeforeValidator(parse_pages),
    AfterValidator(check_page_limit),
    PlainSerializer(format_pages, return_type=str),
    WithJsonSchema(
        {"type": "string", "pattern": r"^\d+(-\d+)?(,\d+(-\d+)?)*$", "examples": ["1-3,5"]}
    ),
]

# The only use of the experimental pipeline API. Fallback: AfterValidator(normalize_format).
FormatName = Annotated[str, validate_as(str).str_strip().str_lower().transform(normalize_format)]

Password = Annotated[SecretStr, PlainSerializer(dump_secret, return_type=str)]
