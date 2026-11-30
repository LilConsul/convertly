"""Converter base class: a Pydantic model whose fields are its options.

Creating an instance validates the options. Metadata (name, formats, requirements) lives in
ClassVars. Subclasses implement only `_convert`; `run` adds the shared checks around it.
"""

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, ClassVar

from pydantic import AliasGenerator, BaseModel, ConfigDict, computed_field, model_validator

from convertly_core.errors import ConversionFailed, ConvertlyError, MissingTool
from convertly_core.requirements import Requirement, check
from convertly_core.results import ConverterOutput
from convertly_core.types import Dimensions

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


class OptionGroup(BaseModel):
    """Base for option mixins shared across converter branches."""

    model_config = OPTION_CONFIG


class Resizable(OptionGroup):
    resize: Dimensions | None = None
    """Fit within WIDTHxHEIGHT, keeping aspect ratio. Never upscales."""


class Converter(BaseModel, ABC):
    model_config = OPTION_CONFIG | ConfigDict(
        model_title_generator=lambda cls: getattr(cls, "name", cls.__name__).upper()
    )

    name: ClassVar[str]
    sources: ClassVar[frozenset[str]]
    targets: ClassVar[frozenset[str]]
    requires: ClassVar[tuple[Requirement, ...]] = ()

    @model_validator(mode="before")
    @classmethod
    def _drop_converter_key(cls, data: Any) -> Any:
        """Accept the {"converter": "<name>"} tag that dumps carry, so round trips work."""
        if isinstance(data, dict) and data.get("converter") == getattr(cls, "name", None):
            return {k: v for k, v in data.items() if k != "converter"}
        return data

    @computed_field
    @property
    def converter(self) -> str:
        return self.name

    def run(self, src: Path, target: str, work_dir: Path) -> ConverterOutput:
        """Template method: requirements, conversion, error wrapping, output checks."""
        for req in self.requires:
            if (reason := check(req)) is not None:
                raise MissingTool(t"{self.name}: {reason}")
        try:
            out = self._convert(src, target, work_dir)
        except ConvertlyError:
            raise
        except Exception as exc:
            raise ConversionFailed(t"{self.name} failed on {src.name}: {exc}") from exc
        for f in out.files:
            if not f.is_file() or f.stat().st_size == 0:
                raise ConversionFailed(t"{self.name} produced no output for {src.name}")
        return out

    @abstractmethod
    def _convert(self, src: Path, target: str, work_dir: Path) -> ConverterOutput: ...
