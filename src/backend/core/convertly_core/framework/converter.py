"""Converter base class: a Pydantic model whose fields are its options.

Creating an instance validates the options. Metadata (name, formats, requirements) lives in
ClassVars. Subclasses implement only `_convert`; `run` adds the shared checks around it.
"""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Annotated, ClassVar, Literal, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict, PrivateAttr, SecretStr, ValidationInfo, field_validator

from convertly_core.errors import ConversionFailedError, ConvertlyError, MissingToolError
from convertly_core.framework.cancel import raise_if_cancelled
from convertly_core.framework.options import OPTION_CONFIG, TARGETS_KEY, sentence_case
from convertly_core.framework.progress import Progress, ProgressCallback
from convertly_core.framework.requirements import Requirement, check

if TYPE_CHECKING:
    from pathlib import Path

    from convertly_core.framework.models import ConverterOutput


class Converter(BaseModel, ABC):
    """Base for every converter. Its Pydantic fields are its options.

    Creating an instance validates the options, so a converter object is always valid.
    Option fields keep attribute docstrings: Pydantic turns them into the descriptions
    shown by ``convertly formats NAME`` and the web form.

    Example:
        ```python
        @register
        class ImageConverter(Converter, Resizable):
            name = "image"
            sources = frozenset({"png", "jpg"})
            targets = frozenset({"png", "jpg"})
            quality: Quality = 90  # + an attribute docstring describing it

            @override
            def _convert(self, src, target, work_dir): ...
        ```

    Attributes:
        name: Unique converter name.
        label: Display name, sentence case. Empty (the default) means `sentence_case`
            of `name`; read it with `display_label()`.
        sources: Canonical formats it reads.
        targets: Canonical formats it writes.
        requires: What it needs (Python modules); missing ones make it unavailable.
        queue: ``slow`` for converters that run long or need heavy system tools; the rest
            run on ``fast``.
    """

    model_config = OPTION_CONFIG | ConfigDict(
        model_title_generator=lambda cls: getattr(cls, "name", cls.__name__).upper()
    )

    name: ClassVar[str]
    label: ClassVar[str] = ""
    sources: ClassVar[frozenset[str]]
    targets: ClassVar[frozenset[str]]
    requires: ClassVar[tuple[Requirement, ...]] = ()
    queue: ClassVar[Literal["fast", "slow"]] = "fast"

    _progress: ProgressCallback | None = PrivateAttr(default=None)

    @classmethod
    def display_label(cls) -> str:
        """The converter's display name: `label`, else the sentence case of `name`."""
        return cls.label or sentence_case(cls.name)

    @classmethod
    def secret_fields(cls) -> set[str]:
        """Find options declared as SecretStr or optional SecretStr."""
        return {name for name, field in cls.model_fields.items() if _is_secret(field.annotation)}

    @classmethod
    def secret_input_names(cls) -> set[str]:
        """Secret field names and their accepted string aliases."""
        names = cls.secret_fields()
        return names | {
            alias
            for name in names
            if isinstance(alias := cls.model_fields[name].validation_alias, str)
        }

    @classmethod
    def describe_file(cls, path: Path) -> dict[str, str]:
        """Facts about a file this converter reads, for `convertly info`: label to value.

        Never raises for a file it cannot read: it returns what it can, or `{}`.
        """
        del path
        return {}

    @classmethod
    def applies(cls, name: str, target: str) -> bool:
        """Whether option `name` does anything when converting to `target` (see `only_for`)."""
        targets = _targets_of(cls, name)
        return targets is None or target in targets

    @field_validator("*")
    @classmethod
    def _only_for_its_targets(cls, value: object, info: ValidationInfo) -> object:
        """Reject a value given for a target the option does not apply to.

        Defaults pass, and so does everything when no target is in the context.
        """
        target = (info.context or {}).get("target")
        name = info.field_name
        if target is None or name is None or cls.applies(name, target):
            return value
        if value != cls.model_fields[name].default:
            listed = ", ".join(sorted(_targets_of(cls, name) or ()))
            raise ValueError(f"{name} only applies to {listed} output")
        return value

    def report_progress(self, fraction: float, stage: str) -> None:
        """Report progress from `_convert`, and stop there if the conversion was cancelled.

        The report itself is a no-op unless the caller passed a callback.

        Args:
            fraction: How much is done, 0.0 to 1.0.
            stage: Short name of the current step, e.g. "encode".

        Raises:
            ConversionCancelledError: The conversion was cancelled (see `cancel_scope`).
        """
        raise_if_cancelled()
        if self._progress is not None:
            self._progress(Progress(fraction, stage))

    def run(
        self,
        src: Path,
        target: str,
        work_dir: Path,
        *,
        progress: ProgressCallback | None = None,
    ) -> ConverterOutput:
        """Run the conversion with the shared checks around `_convert`. Not overridden.

        Args:
            src: Input file.
            target: Canonical target format.
            work_dir: Private directory to write outputs into.
            progress: Receives what `_convert` passes to `report_progress`, during this run only.

        Returns:
            The files produced.

        Raises:
            MissingToolError: A requirement is missing; `_convert` is not called.
            ConversionFailedError: `_convert` crashed or produced a missing or empty file.
            ConvertlyError: Any error `_convert` raised on purpose, unchanged.
        """
        for req in self.requires:
            if (reason := check(req)) is not None:
                raise MissingToolError(f"{self.name}: {reason}")
        self._progress = progress
        try:
            out = self._convert(src, target, work_dir)
        except ConvertlyError:
            raise
        except Exception as exc:
            raise ConversionFailedError(f"{self.name} failed on {src.name}: {exc}") from exc
        finally:
            self._progress = None
        for f in out.files:
            if not f.is_file() or f.stat().st_size == 0:
                raise ConversionFailedError(f"{self.name} produced no output for {src.name}")
        return out

    @abstractmethod
    def _convert(self, src: Path, target: str, work_dir: Path) -> ConverterOutput:
        """Convert `src` into one or more files inside `work_dir`. Implemented by subclasses.

        Raise a `ConvertlyError` subclass for expected problems (wrong password, bad
        input). Anything else is wrapped in `ConversionFailedError` by `run`.
        """


def _is_secret(annotation: object) -> bool:
    origin = get_origin(annotation)
    if origin is Annotated:
        return _is_secret(get_args(annotation)[0])
    return annotation is SecretStr or (
        origin is Union and any(_is_secret(arg) for arg in get_args(annotation))
    )


def _targets_of(cls: type[Converter], name: str) -> frozenset[str] | None:
    """The targets option `name` is marked for with `only_for`, or None when it has no mark."""
    extra = cls.model_fields[name].json_schema_extra
    listed = extra.get(TARGETS_KEY) if isinstance(extra, dict) else None
    return frozenset(str(t) for t in listed) if isinstance(listed, list) else None
