"""Lookups over formats and the conversions between them, for help, errors and pickers."""

import difflib
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Any, Literal

from convertly_core.formats import CATEGORIES, CATEGORY_LABELS, FORMATS, Format
from convertly_core.formats import normalize_format as _normalize
from convertly_core.framework import registry
from convertly_core.framework.catalog_schemas import (
    Catalog,
    CategoryInfo,
    ChoiceInfo,
    ConverterInfo,
    FormatRow,
    OptionInfo,
    OptionType,
    TargetInfo,
)
from convertly_core.framework.options import CHOICE_LABELS_KEY, TARGETS_KEY, sentence_case
from convertly_core.framework.programs import ProgramPathError
from convertly_core.framework.requirements import Program, check

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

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
        installable: The program that `convertly install` can add to make it work, if that is
            all that is missing.
    """

    format: str
    converter: str
    reason: str | None = None
    installable: str | None = None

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
        Target(
            u.target if forward else u.source,
            u.converter,
            u.reason,
            None if (p := installable(registry.find(u.source, u.target))) is None else p.program,
        )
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


def suggest_option(typed: str, names: Iterable[str], n: int = 3) -> list[str]:
    """Option names close to what was typed, best first: the "did you mean" candidates."""
    return difflib.get_close_matches(typed, list(names), n=n, cutoff=0.6)


def unknown_option_message(typed: str, possible: Sequence[str]) -> str:
    """The message for an option nothing has, worded as Click words it.

    The CLI (`--qualty`) and the API's batches (`qualty`) both use it, so the same mistake
    reads the same everywhere.
    """
    message = f"No such option '{typed}'."
    match sorted(possible):
        case []:
            return message
        case [only]:
            return f"{message} Did you mean '{only}'?"
        case several:
            listed = ", ".join(f"'{name}'" for name in several)
            return f"{message} (Did you mean one of: {listed}?)"


def local_availability(cls: type[Converter]) -> str | None:
    """Why `cls` cannot run on this machine (its first missing requirement), or None."""
    for req in cls.requires:
        if (reason := check(req)) is not None:
            return reason
    return None


def installable(cls: type[Converter]) -> Program | None:
    """The program `convertly install` can add to make `cls` work here.

    None when nothing is missing, when something else is missing too, and when the program's
    setting leads nowhere: the setting comes first, so a new copy would not be used.
    """
    match [req for req in cls.requires if check(req) is not None]:
        case [Program(managed=True) as program]:
            try:
                program.locate()
            except ProgramPathError:
                return None
            return program
        case _:
            return None


def converter_categories(cls: type[Converter]) -> list[str]:
    """The categories a converter reads, in family order, without repeats."""
    return sorted({FORMATS[s].category for s in cls.sources}, key=_category_rank)


def _category_key(fmt: str) -> tuple[int, str]:
    return _category_rank(FORMATS[fmt].category), fmt


def _row(source: str, targets: list[TargetInfo]) -> FormatRow:
    cls = FORMATS[source]
    return FormatRow(
        format=source,
        label=cls.label,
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
                TargetInfo(
                    format=t,
                    label=FORMATS[t].label,
                    converter=cls.name,
                    available=reason is None,
                    reason=reason,
                )
                for t in cls.targets
            )
        converters.append(
            ConverterInfo(
                name=cls.name,
                label=cls.display_label(),
                categories=converter_categories(cls),
                options=list(_options_of(cls)),
            )
        )
    rows = [_row(s, by_source[s]) for s in sorted(by_source, key=_category_key)]
    categories = [CategoryInfo(name=c, label=CATEGORY_LABELS[c]) for c in CATEGORIES]
    return Catalog(categories=categories, formats=rows, converters=converters)


def converter_options(name: str) -> list[OptionInfo]:
    """The options of converter `name`, from its JSON schema, in declaration order.

    Raises:
        UnsupportedConversionError: No converter has that name (with suggestions).
    """
    return list(_options_from(registry.describe(name)))


@cache
def _options_of(cls: type[Converter]) -> tuple[OptionInfo, ...]:
    """The options of `cls`, built once per class: its JSON schema never changes."""
    return _options_from(cls.model_json_schema(by_alias=False))


def _options_from(schema: dict[str, Any]) -> tuple[OptionInfo, ...]:
    return tuple(_option(field, prop) for field, prop in registry.public_properties(schema).items())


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
    low, low_open = _bound(schema, "minimum", "exclusiveMinimum")
    high, high_open = _bound(schema, "maximum", "exclusiveMaximum")
    return OptionInfo(
        name=field,
        label=prop.get("title") or sentence_case(field),
        type=kind,
        default=prop.get("default"),
        has_default="default" in prop,
        minimum=low,
        maximum=high,
        exclusive_minimum=low_open,
        exclusive_maximum=high_open,
        choices=_choices(field, prop | schema, schema["enum"]) if kind == "choice" else None,
        description=prop.get("description", ""),
        targets=_targets(prop),
    )


def _choices(field: str, prop: dict[str, Any], values: list[Any]) -> list[ChoiceInfo]:
    """A choice option's values with their labels: `choice_labels`, else `sentence_case`.

    `prop` is the property merged with its unwrapped Optional branch, so `choice_labels` is
    found on either.

    Raises:
        ValueError: If `choice_labels` names a value the option does not have (a typo).
    """
    named = prop.get(CHOICE_LABELS_KEY) or {}
    keys = [str(v) for v in values]
    if unknown := set(named) - set(keys):
        raise ValueError(f"choice_labels for {field!r} name unknown values: {sorted(unknown)}")
    return [ChoiceInfo(value=k, label=named.get(k) or sentence_case(k)) for k in keys]


def _targets(prop: dict[str, Any]) -> list[str] | None:
    """The targets an option is limited to (`only_for`), or None when it applies to all."""
    listed = prop.get(TARGETS_KEY)
    return [str(t) for t in listed] if isinstance(listed, list) else None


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


# --- filtering a catalog (`convertly formats --from ...`, `GET /formats?source=...`) -----------

type FilterField = Literal["source", "target", "group", "converter"]
type FilterKind = Literal["format", "category", "converter"]


@dataclass(frozen=True, slots=True)
class CatalogFilter:
    """What to keep of a catalog, as typed; None for a filter not given.

    Attributes:
        source: A format name or alias: only that row.
        target: A format name or alias: rows that convert to it.
        group: A category key: rows of that category.
        converter: A converter name: each row's targets cut to that converter's.
    """

    source: str | None = None
    target: str | None = None
    group: str | None = None
    converter: str | None = None


@dataclass(frozen=True, slots=True)
class FilterProblem:
    """A filter value nothing has.

    Attributes:
        field: Which filter it was given to.
        kind: What that filter names, for messages: "Unknown category ...".
        value: The text as given.
        suggestions: Close names, best first.
    """

    field: FilterField
    kind: FilterKind
    value: str
    suggestions: tuple[str, ...]


class CatalogFilterError(ValueError):
    """One or more filter values are unknown; `problems` has every one of them."""

    def __init__(self, problems: Sequence[FilterProblem]) -> None:
        self.problems = tuple(problems)
        super().__init__(
            "; ".join(f"unknown {p.kind} '{p.value}' in {p.field}" for p in self.problems)
        )


def _format_filter(field: FilterField, value: str) -> str | FilterProblem:
    """The canonical format a name or alias stands for; extensions and MIME types are refused."""
    typed = value.strip().lower()
    if not typed.startswith(".") and "/" not in typed and (fmt := _canonical(typed)) is not None:
        return fmt
    return FilterProblem(field, "format", value, tuple(suggest_format(value)))


def _name_filter(
    field: FilterField, kind: FilterKind, value: str, names: Sequence[str]
) -> str | FilterProblem:
    typed = value.strip().lower()
    if typed in names:
        return typed
    close = difflib.get_close_matches(typed, list(names), n=3, cutoff=0.6)
    return FilterProblem(field, kind, value, tuple(close))


def filter_catalog(cat: Catalog, f: CatalogFilter) -> Catalog:
    """`cat` cut down to what every given filter keeps (AND); an empty result is no error.

    A filter that is blank once stripped counts as not given.

    Every category stays; `converters` are those of the remaining targets.

    Raises:
        CatalogFilterError: Some values are unknown (all of them are reported at once).
    """
    typed = {
        field: value if value is not None and value.strip() else None
        for field, value in (
            ("source", f.source),
            ("target", f.target),
            ("group", f.group),
            ("converter", f.converter),
        )
    }
    source = None if typed["source"] is None else _format_filter("source", typed["source"])
    target = None if typed["target"] is None else _format_filter("target", typed["target"])
    group = (
        None
        if typed["group"] is None
        else _name_filter("group", "category", typed["group"], list(CATEGORIES))
    )
    conv = (
        None
        if typed["converter"] is None
        else _name_filter(
            "converter", "converter", typed["converter"], [c.name for c in cat.converters]
        )
    )
    if problems := [v for v in (source, target, group, conv) if isinstance(v, FilterProblem)]:
        raise CatalogFilterError(problems)
    rows = list(cat.formats)
    if isinstance(source, str):
        rows = [r for r in rows if r.format == source]
    if isinstance(target, str):
        rows = [r for r in rows if any(t.format == target for t in r.targets)]
    if isinstance(group, str):
        rows = [r for r in rows if r.category == group]
    if isinstance(conv, str):
        rows = [
            r.model_copy(update={"targets": kept})
            for r in rows
            if (kept := [t for t in r.targets if t.converter == conv])
        ]
    used = {t.converter for r in rows for t in r.targets}
    return Catalog(
        categories=cat.categories,
        formats=rows,
        converters=[c for c in cat.converters if c.name in used],
    )
