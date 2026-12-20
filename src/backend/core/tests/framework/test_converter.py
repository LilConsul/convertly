from typing import override

import pytest
from pydantic import ValidationError

from convertly_core.errors import ConversionFailedError, InvalidInputError, MissingToolError
from convertly_core.framework.converter import Converter
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.options import Resizable, nice_title
from convertly_core.framework.progress import Progress
from convertly_core.framework.requirements import Module


class Dummy(Converter):
    name = "dummy"
    sources = frozenset({"png"})
    targets = frozenset({"jpg"})
    min_ssim: float = 0.9
    """How close."""
    payload: bytes = b"x"
    """Bytes written."""

    @override
    def _convert(self, src, source, target, work_dir):
        out = work_dir / "o.jpg"
        if self.payload != b"none":
            out.write_bytes(self.payload)
        return ConverterOutput(files=[out])


def test_kebab_and_snake_both_accepted():
    assert Dummy.model_validate({"min-ssim": 0.95}).min_ssim == 0.95
    assert Dummy(min_ssim=0.95).min_ssim == 0.95


def test_unknown_option_rejected():
    with pytest.raises(ValidationError) as exc:
        Dummy.model_validate({"bogus": 1})
    assert exc.value.errors()[0]["loc"] == ("bogus",)


def test_frozen():
    with pytest.raises(ValidationError):
        Dummy().min_ssim = 0.95


def test_schema_titles_and_descriptions():
    schema = Dummy.model_json_schema(by_alias=False)
    assert schema["title"] == "DUMMY"
    assert schema["properties"]["min_ssim"]["title"] == "Min SSIM"
    assert schema["properties"]["min_ssim"]["description"] == "How close."


def test_metadata_is_not_options():
    assert set(Dummy.model_fields) == {"min_ssim", "payload"}


@pytest.mark.parametrize(
    ("name", "title"),
    [
        ("min_ssim", "Min SSIM"),
        ("dpi", "DPI"),
        ("strip_metadata", "Strip metadata"),
        ("crf_value", "CRF value"),
    ],
)
def test_nice_title(name, title):
    assert nice_title(name, None) == title


def test_run_happy(tmp_path):
    out = Dummy().run(tmp_path / "in.png", "png", "jpg", tmp_path)
    assert out.files == [tmp_path / "o.jpg"]


def test_run_wraps_unexpected(tmp_path):
    class Boom(Dummy):
        @override
        def _convert(self, src, source, target, work_dir):
            raise RuntimeError("boom")

    with pytest.raises(ConversionFailedError) as exc:
        Boom().run(tmp_path / "in.png", "png", "jpg", tmp_path)
    assert isinstance(exc.value.__cause__, RuntimeError)


def test_run_passes_convertly_errors(tmp_path):
    class Picky(Dummy):
        @override
        def _convert(self, src, source, target, work_dir):
            raise InvalidInputError("nope")

    with pytest.raises(InvalidInputError):
        Picky().run(tmp_path / "in.png", "png", "jpg", tmp_path)


@pytest.mark.parametrize("payload", [b"", b"none"])
def test_run_rejects_empty_or_missing_output(tmp_path, payload):
    with pytest.raises(ConversionFailedError):
        Dummy(payload=payload).run(tmp_path / "in.png", "png", "jpg", tmp_path)


def test_run_checks_requirements_first(tmp_path):
    class Needy(Dummy):
        requires = (Module("no_such_mod_xyz", extra="x"),)

    with pytest.raises(MissingToolError, match="no_such_mod_xyz not installed"):
        Needy().run(tmp_path / "in.png", "png", "jpg", tmp_path)
    assert not (tmp_path / "o.jpg").exists()


def test_resizable_mixin():
    class R(Dummy, Resizable):
        pass

    assert R(resize="10x20").resize == (10, 20)
    assert "resize" in R.model_json_schema()["properties"]


class Reporting(Converter):
    name = "reporting"
    sources = frozenset({"png"})
    targets = frozenset({"jpg"})

    @override
    def _convert(self, src, source, target, work_dir):
        self.report_progress(0.5, "half")
        out = work_dir / "o.jpg"
        out.write_bytes(b"x")
        return ConverterOutput(files=[out])


def test_report_progress_is_a_noop_without_callback(tmp_path):
    src = tmp_path / "a.png"
    src.write_bytes(b"x")
    Reporting().run(src, "png", "jpg", tmp_path)  # no callback: must not fail


def test_report_progress_forwards_to_run_callback(tmp_path):
    src = tmp_path / "a.png"
    src.write_bytes(b"x")
    seen = []
    Reporting().run(src, "png", "jpg", tmp_path, progress=seen.append)
    assert seen == [Progress(0.5, "half")]


def test_callback_is_uninstalled_after_run(tmp_path):
    src = tmp_path / "a.png"
    src.write_bytes(b"x")
    seen = []
    conv = Reporting()
    conv.run(src, "png", "jpg", tmp_path, progress=seen.append)
    conv.report_progress(0.9, "late")
    assert seen == [Progress(0.5, "half")]


def test_callback_is_not_an_option():
    assert "progress" not in Reporting.model_json_schema().get("properties", {})
    assert Reporting().model_dump() == {}
