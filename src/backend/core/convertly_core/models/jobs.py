"""Job model over a discriminated union of every registered converter.

A Job survives a JSON round trip (API -> queue -> worker) with its converter's exact class
and typed options. Secrets travel only when dumped with context={"reveal_secrets": True}.
"""

import functools
import uuid
from pathlib import Path
from typing import Annotated, Any, Protocol, Union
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
from convertly_core.framework.converter import Converter
from convertly_core.options.types import FormatName


class JobSpec(Protocol):
    """The typed view of a `Job` (whose class is built at runtime, see `job_model`).

    Attributes:
        id: Time-ordered job id.
        src: Input file.
        target: Canonical target format.
        converter: The converter with validated options.
        out_dir: Where to write; None means next to the input.
    """

    id: UUID
    src: Path
    target: str
    converter: Converter
    out_dir: Path | None


def converter_tag(v: Any) -> str | None:
    """Discriminator: the converter name of raw data (``{"converter": ...}``) or an instance."""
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
    """Validator/serializer for "any registered converter", picked by its name tag."""
    return TypeAdapter(_union())


@functools.cache
def job_model() -> type[BaseModel]:
    """Build (once) the `Job` model over every registered converter.

    Returns:
        The `Job` class. Also importable as ``convertly_core.Job``.
    """
    any_converter = _union()

    class Job(BaseModel):
        """A queued conversion that survives a JSON round trip (API -> queue -> worker).

        Dump with ``context={"reveal_secrets": True}`` only when handing the job to the
        queue; otherwise passwords are masked.

        Attributes:
            id: Time-ordered UUIDv7.
            src: Input file; must exist.
            target: Canonical target format.
            converter: The converter instance with validated options.
            out_dir: Where to write; defaults to the input's folder.
        """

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
            # The union validated the options without knowing the target; validate them
            # again with the same context convert() uses, so target-specific rules apply.
            options = self.converter.model_dump(context={"reveal_secrets": True})
            self.converter = cls.model_validate(
                options, context={"source": source, "target": self.target}
            )
            return self

    return Job


def clear_cache() -> None:
    """Rebuild the union and `Job` on next use (after registering converters, in tests)."""
    _union.cache_clear()
    converter_adapter.cache_clear()
    job_model.cache_clear()


def __getattr__(name: str) -> Any:
    if name == "Job":
        return job_model()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
