from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from convertly_core.framework.models import (
    ConversionResult,
    ConverterOutput,
    FidelityReport,
    WebpReport,
)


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


def webp_report(**kw):
    base: dict[str, Any] = {
        "original_size": 1_200_000,
        "new_size": 410_000,
        "mode": "lossy",
        "quality": 78,
        "ssim": 0.9731,
    }
    return WebpReport(**(base | kw))


def test_webp_report_saved_percent():
    assert webp_report(original_size=1000, new_size=340).saved_percent == 66.0
    assert webp_report(original_size=100, new_size=120).saved_percent == -20.0
    assert webp_report(original_size=0, new_size=10).saved_percent == 0.0


def test_saved_percent_is_in_the_dump():
    assert webp_report(original_size=1000, new_size=340).model_dump(mode="json")[
        "saved_percent"
    ] == pytest.approx(66.0)


def test_lossless_report_dumps_without_quality():
    report = WebpReport(original_size=10, new_size=5, mode="lossless", ssim=1.0)
    assert "quality" not in report.model_dump(mode="json")
    assert report.describe() == "lossless, SSIM 1.000"


def test_lossy_report_describe():
    assert webp_report().describe() == "lossy, quality 78, SSIM 0.973"


def test_result_without_report_dumps_no_key():
    assert "report" not in result().model_dump()
    assert result().report is None


def test_result_with_report_dumps_it():
    dumped = result(report=webp_report()).model_dump(mode="json")
    assert dumped["report"]["kind"] == "webp"


def test_summary_with_report():
    line = result(
        source_format="jpg", output=Path("photo.webp"), converter="webp", report=webp_report()
    ).summary()
    assert line == (
        "jpg -> photo.webp (webp), 1.2 MB -> 410 kB (-66%), lossy, quality 78, SSIM 0.973"
    )


def test_summary_with_bigger_result():
    line = result(report=webp_report(original_size=100, new_size=120)).summary()
    assert "100 B -> 120 B (+20%)" in line


def test_summary_prints_zero_percent_without_a_sign():
    same = result(report=webp_report(original_size=1000, new_size=1000))
    assert "1.0 kB -> 1.0 kB (0%)" in same.summary()
    nearly = result(report=webp_report(original_size=100_000, new_size=100_200))
    assert "(0%)" in nearly.summary()
    assert "-0%" not in nearly.summary()


def test_webp_report_schema_describes_each_field_not_the_docstring():
    schema = WebpReport.model_json_schema(mode="serialization")

    assert "Attributes:" not in schema["description"]
    assert "\n" not in schema["description"]
    for name, field in schema["properties"].items():
        assert field.get("description"), name


def fidelity_report(**kw):
    base: dict[str, Any] = {
        "text_match": 0.9661,
        "structure": {"tables": {"source": 2, "result": 1}},
        "order_ok": True,
        "warnings": [],
    }
    return FidelityReport(**(base | kw))


def test_fidelity_report_describe():
    assert fidelity_report().describe() == (
        "text match 96%, structure OK (Similarity estimate, not a guarantee.)"
    )
    assert fidelity_report(text_match=0.999, warnings=["1 table not kept", "x"]).describe() == (
        "text match 99%, 1 table not kept, x (Similarity estimate, not a guarantee.)"
    )


def test_summary_with_fidelity_report_has_no_sizes():
    line = result(
        source_format="pdf",
        output=Path("doc.md"),
        converter="pdf_to_text",
        report=fidelity_report(),
    ).summary()
    assert line == (
        "pdf -> doc.md (pdf_to_text), text match 96%, structure OK"
        " (Similarity estimate, not a guarantee.)"
    )
