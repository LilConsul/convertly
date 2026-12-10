import pytest

from convertly_core import (
    InvalidInputError,
    InvalidOptionsError,
    OutputExistsError,
    UnsupportedConversionError,
    convert,
    plan_conversion,
)


def test_plan_names_the_real_output(make_image, tmp_path):
    src = make_image("photo.png")
    plan = plan_conversion(src, "jpg", {}, out_dir=tmp_path / "out")
    assert plan.output == tmp_path / "out" / "photo.jpg"
    assert (plan.source_format, plan.target_format, plan.converter) == ("png", "jpg", "image")
    assert "strip_metadata" in plan.options
    assert not plan.output.exists()
    assert convert(src, "jpg", out_dir=tmp_path / "out").output == plan.output


def test_plan_refuses_existing_output(make_image):
    src = make_image("photo.png")
    (src.parent / "photo.jpg").write_bytes(b"x")
    with pytest.raises(OutputExistsError):
        plan_conversion(src, "jpg")
    assert plan_conversion(src, "jpg", overwrite=True).output.name == "photo.jpg"


def test_plan_checks_input_and_options(tmp_path, make_image):
    with pytest.raises(InvalidInputError):
        plan_conversion(tmp_path / "missing.png", "jpg")
    with pytest.raises(InvalidOptionsError):
        plan_conversion(make_image(), "png", {"quality": 80})


def test_plan_unknown_target_is_unsupported(make_image):
    with pytest.raises(UnsupportedConversionError):
        plan_conversion(make_image(), "nope")


def test_plan_uses_given_name(make_image, tmp_path):
    plan = plan_conversion(make_image("in.png"), "jpg", name="small.jpg")
    assert plan.output == tmp_path / "small.jpg"


def test_plan_rejects_a_path_as_name(make_image):
    with pytest.raises(InvalidOptionsError, match="not a path"):
        plan_conversion(make_image("in.png"), "jpg", name="a/small.jpg")
