"""Job model over a discriminated union of every registered converter.

A Job survives a JSON round trip (API -> queue -> worker) with its converter's exact class
and typed options. Secrets travel only when dumped with context={"reveal_secrets": True}.
"""

import functools
import uuid
from typing import Annotated, Any, Union
from uuid import UUID

from pydantic import (
    BaseModel,
    DirectoryPath,
    Discriminator,
    Field,
    FilePath,
    Tag,
    TypeAdapter,
    model_validator,
)

from convertly_core.formats import detect_format
from convertly_core.framework import registry
from convertly_core.options.types import FormatName


def converter_tag(v: Any) -> str | None:
    if isinstance(v, dict):
        return v.get("converter")
    return getattr(v, "name", None)


@functools.cache
def _union() -> Any:
    classes = registry.classes()
    if not classes:
        raise RuntimeError("no converters registered")
    members = tuple(Annotated[c, Tag(c.name)] for c in classes)
    return Annotated[Union[*members], Discriminator(converter_tag)]


@functools.cache
def converter_adapter() -> TypeAdapter:
    return TypeAdapter(_union())


@functools.cache
def job_model() -> type[BaseModel]:
    any_converter = _union()

    class Job(BaseModel):
        id: UUID = Field(default_factory=uuid.uuid7)
        src: FilePath
        target: FormatName
        converter: any_converter
        out_dir: DirectoryPath | None = None

        @model_validator(mode="after")
        def _pair_supported(self) -> Job:
            cls = type(self.converter)
            source = detect_format(self.src)
            if source not in cls.sources or self.target not in cls.targets:
                raise ValueError(f"{cls.name} cannot convert {source} to {self.target}")
            return self

    return Job


def clear_cache() -> None:
    _union.cache_clear()
    converter_adapter.cache_clear()
    job_model.cache_clear()


def __getattr__(name: str) -> Any:
    if name == "Job":
        return job_model()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
