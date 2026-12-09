"""Lookups over formats and the conversions between them, for help, errors and pickers."""

import difflib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, JsonValue

from convertly_core.formats import CATEGORIES, FORMATS, Format
from convertly_core.formats import normalize_format as _normalize
from convertly_core.framework import registry
from convertly_core.framework.options import kebab
from convertly_core.framework.requirements import check

if TYPE_CHECKING:
    from collections.abc import Callable

    from convertly_core.framework.converter import Converter

type Availability = Callable[[type[Converter]], str | None]
"""Why a converter cannot run (one line, how to fix it), or None if it can."""


def _category_rank(category: str) -> int:
    """Where a category's group goes: the order its family was defined in."""
    return list(CATEGORIES).index(category)


@dataclass(frozen=True, slots=True)
class Target:
    """A format reachable from (or leading to) another one.

    Attributes:
        format: Canonical name of the other format.
        converter: Name of the converter that does the conversion.
        reason: What is missing on this machine, or None if it works.
    """

    format: str
    converter: str
    reason: str | None = None

    @property
    def available(self) -> bool:
        """True if the conversion works on this machine."""
        return self.reason is None


def _canonical(name: str) -> str | None:
    try:
        return _normalize(name)
    except ValueError:
        return None


def _collect(name: str, *, forward: bool) -> list[Target]:
    """Targets of source `name` when `forward`, else sources of target `name`."""
    found = [
        Target(c.target if forward else c.source, c.converter)
        for c in registry.supported()
        if (c.source if forward else c.target) == name
    ]
    found += [
        Target(u.target if forward else u.source, u.converter, u.reason)
        for u in registry.unavailable()
        if (u.source if forward else u.target) == name
    ]
    return sorted(found, key=lambda t: (not t.available, t.format))


def targets_for(source: str) -> list[Target]:
    """Formats `source` converts to: available first, then by name. Unknown source gives []."""
    canonical = _canonical(source)
    return [] if canonical is None else _collect(canonical, forward=True)


def sources_for(target: str) -> list[Target]:
    """Formats that convert to `target`; `Target.format` is the source. Unknown gives []."""
    canonical = _canonical(target)
    return [] if canonical is None else _collect(canonical, forward=False)


def format_names() -> dict[str, str]:
    """Every format name and alias, mapped to its canonical name."""
    names: dict[str, str] = {}
    for name, cls in FORMATS.items():
        names[name] = name
        names.update(dict.fromkeys(cls.aliases, name))
    return names


def suggest_format(text: str, n: int = 3) -> list[str]:
    """Canonical format names close to what was typed, best first, without duplicates.

    A name that is known once a leading dot and case are dropped (`.PNG`) is the only suggestion.
    """
    typed = text.strip().removeprefix(".").lower()
    names = format_names()
    if typed in names:
        return [names[typed]]
    out: list[str] = []
    for name in difflib.get_close_matches(typed, names, n=n, cutoff=0.6):
        canonical = names[name]
        if canonical not in out:
            out.append(canonical)
    return out[:n]


# --- the public catalog shape: what `convertly formats --json` and the API return -------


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
    """One converter option, as a form field or a CLI flag."""

    name: str = Field(description='Field name, the key in a conversion\'s options: "min_ssim".')
    flag: str = Field(description='CLI flag: "--quality", or "--x/--no-x" for a boolean.')
    type: OptionType = Field(description="Kind of value; text is validated by the converter.")
    default: JsonValue = Field(description="Default value; null when there is none.")
    has_default: bool = Field(description="False when leaving the option out means no value.")
    minimum: float | None = Field(description="Lower bound, if any.")
    maximum: float | None = Field(description="Upper bound, if any.")
    exclusive_minimum: bool = Field(description="The lower bound itself is not allowed.")
    exclusive_maximum: bool = Field(description="The upper bound itself is not allowed.")
    choices: list[str] | None = Field(description="Allowed values of a choice option.")
    description: str = Field(description="What the option does.")


class ConverterInfo(BaseModel):
    """A converter and its options."""

    name: str = Field(description='Converter name, e.g. "image".')
    categories: list[str] = Field(description="Categories of the formats it reads.")
    options: list[OptionInfo] = Field(description="Its options, in declaration order.")


class Catalog(BaseModel):
    """Every registered conversion and every converter's options."""

    formats: list[FormatRow] = Field(description="One row per source format.")
    converters: list[ConverterInfo] = Field(description="Every registered converter.")


def local_availability(cls: type[Converter]) -> str | None:
    """Why `cls` cannot run on this machine (its first missing requirement), or None."""
    for req in cls.requires:
        if (reason := check(req)) is not None:
            return reason
    return None


def _category_key(fmt: str) -> tuple[int, str]:
    return _category_rank(FORMATS[fmt].category), fmt


def _row(source: str, targets: list[TargetInfo]) -> FormatRow:
    cls = FORMATS[source]
    return FormatRow(
        format=source,
        category=cls.category,
        aliases=list(cls.aliases),
        extensions=list(cls.extensions),
        mime=cls.mime,
        targets=sorted(targets, key=lambda t: (not t.available, t.format)),
    )


def catalog(available: Availability = local_availability) -> Catalog:
    """Every registered conversion, with availability decided by `available`.

    Rows are sorted by category, then name; converters keep registration order.
    """
    by_source: dict[str, list[TargetInfo]] = {}
    converters: list[ConverterInfo] = []
    for cls in registry.classes():
        reason = available(cls)
        for source in cls.sources:
            by_source.setdefault(source, []).extend(
                TargetInfo(format=t, converter=cls.name, available=reason is None, reason=reason)
                for t in cls.targets
            )
        categories = sorted({FORMATS[s].category for s in cls.sources}, key=_category_rank)
        converters.append(
            ConverterInfo(name=cls.name, categories=categories, options=converter_options(cls.name))
        )
    rows = [_row(s, by_source[s]) for s in sorted(by_source, key=_category_key)]
    return Catalog(formats=rows, converters=converters)


def converter_options(name: str) -> list[OptionInfo]:
    """The options of converter `name`, from its JSON schema, in declaration order.

    Raises:
        UnsupportedConversionError: No converter has that name (with suggestions).
    """
    schema = registry.describe(name)
    return [_option(field, prop) for field, prop in schema.get("properties", {}).items()]


def _unwrap(prop: dict[str, Any]) -> dict[str, Any]:
    """An Optional (`anyOf` with null) as its non-null branch; anything else unchanged."""
    if "anyOf" not in prop:
        return prop
    branches = [b for b in prop["anyOf"] if b != {"type": "null"}]
    return branches[0] if len(branches) == 1 else {}


def _kind(schema: dict[str, Any]) -> OptionType:
    if "enum" in schema:
        return "choice"
    match schema.get("type"):
        case "integer":
            return "integer"
        case "number":
            return "number"
        case "boolean":
            return "boolean"
        case _:
            return "text"


def _bound(schema: dict[str, Any], inclusive: str, exclusive: str) -> tuple[float | None, bool]:
    for key, is_open in ((inclusive, False), (exclusive, True)):
        value = schema.get(key)
        if isinstance(value, int | float):
            return value, is_open
    return None, False


def _option(field: str, prop: dict[str, Any]) -> OptionInfo:
    schema = _unwrap(prop)
    kind = _kind(schema)
    flag = kebab(field)
    low, low_open = _bound(schema, "minimum", "exclusiveMinimum")
    high, high_open = _bound(schema, "maximum", "exclusiveMaximum")
    return OptionInfo(
        name=field,
        flag=f"--{flag}/--no-{flag}" if kind == "boolean" else f"--{flag}",
        type=kind,
        default=prop.get("default"),
        has_default="default" in prop,
        minimum=low,
        maximum=high,
        exclusive_minimum=low_open,
        exclusive_maximum=high_open,
        choices=[str(c) for c in schema["enum"]] if kind == "choice" else None,
        description=prop.get("description", ""),
    )


# --- resolving what someone typed (`convertly formats QUERY`) ----------------------------

type Via = Literal["format", "category", "converter", "extension", "mime", "none"]


@dataclass(frozen=True, slots=True)
class Match:
    """What a query named.

    Attributes:
        query: The text as typed.
        via: How it matched: ``category`` also when a converter has the same name.
        formats: Canonical formats matched (a name, an alias, an extension or a MIME type).
        categories: Categories matched.
        converters: Converter names matched.
        suggestions: Close names (formats, categories, converters) when nothing matched.
    """

    query: str
    via: Via
    formats: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    converters: tuple[str, ...] = ()
    suggestions: tuple[str, ...] = ()


def resolve(text: str) -> Match:
    """Work out what `text` names: a format, a category or converter, an extension or a MIME type.

    Tried in that order on the trimmed, lowercased text; never touches the file system.
    """
    typed = text.strip().lower()
    if (fmt := _canonical(typed)) is not None:
        return Match(text, "format", formats=(fmt,))
    categories = tuple(c for c in CATEGORIES if c == typed)
    converters = tuple(c.name for c in registry.classes() if c.name == typed)
    if categories or converters:
        via: Via = "category" if categories else "converter"
        return Match(text, via, categories=categories, converters=converters)
    if typed.startswith(".") and (found := _formats_where(lambda f: typed in f.extensions)):
        return Match(text, "extension", formats=found)
    if "/" in typed and (found := _formats_where(lambda f: f.mime == typed)):
        return Match(text, "mime", formats=found)
    return Match(text, "none", suggestions=tuple(_suggest_any(typed)))


def _formats_where(test: Callable[[type[Format]], bool]) -> tuple[str, ...]:
    return tuple(sorted(name for name, cls in FORMATS.items() if test(cls)))


def _suggest_any(typed: str, n: int = 3) -> list[str]:
    """Close names over formats (as canonical), categories and converters, best first."""
    names = format_names()
    names.update({c: c for c in CATEGORIES})
    names.update({c.name: c.name for c in registry.classes()})
    out: list[str] = []
    for name in difflib.get_close_matches(typed, names, n=n * 2, cutoff=0.6):
        if (canonical := names[name]) not in out:
            out.append(canonical)
    return out[:n]
