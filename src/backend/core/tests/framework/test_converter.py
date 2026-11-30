from typing import override

import pytest
from pydantic import ValidationError

from convertly_core.errors import ConversionFailed, MissingTool, WrongPassword
from convertly_core.framework.converter import Converter
from convertly_core.framework.requirements import Module
from convertly_core.models.results import ConverterOutput
from convertly_core.options import Resizable, nice_title
from convertly_core.options.types import Ssim


class Dummy(Converter):
    name = "dummy"
    sources = frozenset({"png"})
    targets = frozenset({"jpg"})
    min_ssim: Ssim = 0.9
    """How close."""
    payload: bytes = b"x"
    """Bytes written."""

    @override
    def _convert(self, src, target, work_dir):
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


def test_converter_key_round_trip():
    assert Dummy.model_validate({"converter": "dummy"}) == Dummy()
    assert Dummy().model_dump() == {"min_ssim": 0.9, "payload": b"x", "converter": "dummy"}
    with pytest.raises(ValidationError):
        Dummy.model_validate({"converter": "other"})


def test_schema_titles_and_descriptions():
    schema = Dummy.model_json_schema(by_alias=False)
    assert schema["title"] == "DUMMY"
    assert schema["properties"]["min_ssim"]["title"] == "Min SSIM"
    assert schema["properties"]["min_ssim"]["description"] == "How close."


def test_metadata_is_not_options():
    assert set(Dummy.model_fields) == {"min_ssim", "payload"}


@pytest.mark.parametrize(
    ("name", "title"),
    [("min_ssim", "Min SSIM"), ("dpi", "DPI"), ("strip_metadata", "Strip Metadata")],
)
def test_nice_title(name, title):
    assert nice_title(name, None) == title


def test_run_happy(tmp_path):
    out = Dummy().run(tmp_path / "in.png", "jpg", tmp_path)
    assert out.files == [tmp_path / "o.jpg"]


def test_run_wraps_unexpected(tmp_path):
    class Boom(Dummy):
        @override
        def _convert(self, src, target, work_dir):
            raise RuntimeError("boom")

    with pytest.raises(ConversionFailed) as exc:
        Boom().run(tmp_path / "in.png", "jpg", tmp_path)
    assert isinstance(exc.value.__cause__, RuntimeError)


def test_run_passes_convertly_errors(tmp_path):
    class Locked(Dummy):
        @override
        def _convert(self, src, target, work_dir):
            raise WrongPassword("nope")

    with pytest.raises(WrongPassword):
        Locked().run(tmp_path / "in.png", "jpg", tmp_path)


@pytest.mark.parametrize("payload", [b"", b"none"])
def test_run_rejects_empty_or_missing_output(tmp_path, payload):
    with pytest.raises(ConversionFailed):
        Dummy(payload=payload).run(tmp_path / "in.png", "jpg", tmp_path)


def test_run_checks_requirements_first(tmp_path):
    class Needy(Dummy):
        requires = (Module("no_such_mod_xyz", extra="x"),)

    with pytest.raises(MissingTool, match="no_such_mod_xyz not installed"):
        Needy().run(tmp_path / "in.png", "jpg", tmp_path)
    assert not (tmp_path / "o.jpg").exists()


def test_resizable_mixin():
    class R(Dummy, Resizable):
        pass

    assert R(resize="10x20").resize == (10, 20)
    assert "resize" in R.model_json_schema()["properties"]
