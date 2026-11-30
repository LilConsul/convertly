"""Shared Pydantic config for every options model (converters and option mixins)."""

from pydantic import AliasGenerator, ConfigDict

_ACRONYMS = {"ssim", "dpi", "fps", "crf"}


def kebab(name: str) -> str:
    """Field name -> CLI/alias spelling: min_ssim -> min-ssim."""
    return name.replace("_", "-")


def nice_title(field_name: str, info: object) -> str:
    """Form label for a field: min_ssim -> "Min SSIM"."""
    return " ".join(w.upper() if w in _ACRONYMS else w.capitalize() for w in field_name.split("_"))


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
