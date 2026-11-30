"""Converter base class: a Pydantic model whose fields are its options.

Creating an instance validates the options. Metadata (name, formats, requirements) lives in
ClassVars. Subclasses implement only `_convert`; `run` adds the shared checks around it.
"""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, ClassVar

from pydantic import BaseModel, ConfigDict

from convertly_core.errors import ConversionFailedError, ConvertlyError, MissingToolError
from convertly_core.framework.requirements import Requirement, check
from convertly_core.options import OPTION_CONFIG

if TYPE_CHECKING:
    from pathlib import Path

    from convertly_core.models import ConverterOutput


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
        sources: Canonical formats it reads.
        targets: Canonical formats it writes.
        requires: What it needs (Python modules); missing ones make it unavailable.
    """

    model_config = OPTION_CONFIG | ConfigDict(
        model_title_generator=lambda cls: getattr(cls, "name", cls.__name__).upper()
    )

    name: ClassVar[str]
    sources: ClassVar[frozenset[str]]
    targets: ClassVar[frozenset[str]]
    requires: ClassVar[tuple[Requirement, ...]] = ()

    def run(self, src: Path, target: str, work_dir: Path) -> ConverterOutput:
        """Run the conversion with the shared checks around `_convert`. Not overridden.

        Args:
            src: Input file.
            target: Canonical target format.
            work_dir: Private directory to write outputs into.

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
        try:
            out = self._convert(src, target, work_dir)
        except ConvertlyError:
            raise
        except Exception as exc:
            raise ConversionFailedError(f"{self.name} failed on {src.name}: {exc}") from exc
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
