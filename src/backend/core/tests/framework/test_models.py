from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from convertly_core.framework.models import ConversionResult, ConverterOutput


def result(**kw):
    base: dict[str, Any] = {
        "output": Path("a.jpg"),
        "source_format": "png",
        "target_format": "jpg",
        "converter": "image",
    }
    return ConversionResult(**(base | kw))


def test_files_omitted_when_empty():
    assert "files" not in result().model_dump()
    assert result(files=["p1.png"]).model_dump()["files"] == ["p1.png"]


def test_summary():
    assert result().summary() == "png -> a.jpg (image)"
    assert result(files=["a", "b"]).summary() == "png -> a.jpg (image), 2 files zipped"


def test_converter_output_needs_a_file():
    with pytest.raises(ValidationError):
        ConverterOutput(files=[])
