"""Converter base class: a Pydantic model whose fields are its options.

Creating an instance validates the options. Metadata (name, formats, requirements) lives in
ClassVars. Subclasses implement only `_convert`; `run` adds the shared checks around it.
"""

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, computed_field, model_validator

from convertly_core.errors import ConversionFailed, ConvertlyError, MissingTool
from convertly_core.framework.requirements import Requirement, check
from convertly_core.models.results import ConverterOutput
from convertly_core.options.config import OPTION_CONFIG


class Converter(BaseModel, ABC):
    """Base for every converter. Its Pydantic fields are its options.

    Creating an instance validates the options, so a converter object is always valid.
    Option fields keep attribute docstrings: Pydantic turns them into the descriptions
    shown by ``convertly formats NAME`` and the web form.

    Example:
        ```python
        @register
        class AudioConverter(MediaConverter):
            name = "audio"
            sources = targets = frozenset({"mp3", "wav"})
            bitrate: Bitrate = "192k"  # + an attribute docstring describing it

            @override
            def _convert(self, src, target, work_dir): ...
        ```

    Attributes:
        name: Unique converter name; also the tag in serialized jobs.
        sources: Canonical formats it reads.
        targets: Canonical formats it writes.
        requires: Programs and modules it needs; missing ones make it unavailable.
    """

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
        """The converter name, included in dumps so a job can be validated back."""
        return self.name

    def run(self, src: Path, target: str, work_dir: Path) -> ConverterOutput:
        """Run the conversion with the shared checks around `_convert`. Not overridden.

        Args:
            src: Input file.
            target: Canonical target format.
            work_dir: Private directory to write outputs into.

        Returns:
            The files produced and an optional report.

        Raises:
            MissingTool: A requirement is missing; `_convert` is not called.
            ConversionFailed: `_convert` crashed or produced a missing or empty file.
            ConvertlyError: Any error `_convert` raised on purpose, unchanged.
        """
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
    def _convert(self, src: Path, target: str, work_dir: Path) -> ConverterOutput:
        """Convert `src` into one or more files inside `work_dir`. Implemented by subclasses.

        Raise a `ConvertlyError` subclass for expected problems (wrong password, bad
        input). Anything else is wrapped in `ConversionFailed` by `run`.
        """
