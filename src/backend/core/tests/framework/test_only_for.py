from typing import TYPE_CHECKING, override

import pytest
from pydantic import MISSING, Field, ValidationError

from convertly_core.framework import Converter
from convertly_core.framework.options import Quality, only_for

if TYPE_CHECKING:
    from pathlib import Path

    from convertly_core.framework.models import ConverterOutput


class _Shrink(Converter):
    name = "shrink"
    sources = frozenset({"png"})
    targets = frozenset({"png", "jpg"})

    quality: Quality | MISSING = Field(MISSING, json_schema_extra=only_for("jpg"))
    """Quality."""
    keep: bool = True
    """Keep."""

    @override
    def _convert(self, src: Path, source: str, target: str, work_dir: Path) -> ConverterOutput:
        raise NotImplementedError


def test_applies_reads_the_declared_targets():
    assert _Shrink.applies("quality", "jpg")
    assert not _Shrink.applies("quality", "png")
    assert _Shrink.applies("keep", "png")


def test_schema_lists_the_targets():
    prop = _Shrink.model_json_schema()["properties"]["quality"]
    assert prop["targets"] == ["jpg"]


def test_option_for_another_target_is_rejected():
    with pytest.raises(ValidationError, match="quality only applies to jpg output"):
        _Shrink.model_validate({"quality": 80}, context={"target": "png"})


def test_option_for_its_target_or_without_context_is_kept():
    assert _Shrink.model_validate({"quality": 80}, context={"target": "jpg"}).quality == 80
    assert _Shrink.model_validate({"quality": 80}).quality == 80
    assert _Shrink.model_validate({}, context={"target": "png"}).keep is True
