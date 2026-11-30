from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from convertly_core.models.results import (
    ConversionResult,
    ConverterOutput,
    FidelityReport,
    Report,
    WebpReport,
)


def webp(**kw):
    base = dict(original_size=1000, new_size=250, mode="lossy", quality=80, ssim=0.98)
    return WebpReport(**(base | kw))


def test_saved_percent():
    assert webp().saved_percent == 75.0
    assert webp(original_size=0, new_size=0).saved_percent == 0.0


def test_lossless_quality_omitted_from_dump():
    r = WebpReport(original_size="1KB", new_size=500, mode="lossless", ssim=1.0)
    dumped = r.model_dump()
    assert "quality" not in dumped and dumped["saved_percent"] == 50.0


def test_report_union_by_kind():
    r = TypeAdapter(Report).validate_python(
        {
            "kind": "fidelity",
            "text_match": 0.9,
            "structure": {"tables": [5, 4]},
            "order_ok": True,
            "warnings": [],
        }
    )
    assert isinstance(r, FidelityReport)
    assert r.structure == {"tables": (5, 4)}
    assert r.disclaimer == "Similarity estimate, not a guarantee."


def result(**kw):
    base = dict(output=Path("a.jpg"), source_format="png", target_format="jpg", converter="image")
    return ConversionResult(**(base | kw))


def test_files_omitted_when_empty():
    assert "files" not in result().model_dump()
    assert result(files=["p1.png"]).model_dump()["files"] == ["p1.png"]


def test_summary_mentions_output_and_savings():
    assert "a.jpg" in result().summary()
    assert "75.0%" in result(report=webp()).summary()


def test_converter_output_needs_a_file():
    with pytest.raises(ValidationError):
        ConverterOutput(files=[])
