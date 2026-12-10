from pathlib import Path

import pytest

from convertly_core.engine.batch import check_name_template, render_name
from convertly_core.errors import InvalidOptionsError


def test_render_name():
    assert (
        render_name("{stem}-small.{ext}", src=Path("a/photo.PNG"), target_ext="webp", n=3)
        == "photo-small.webp"
    )
    assert (
        render_name("{n}_{stem}.{source_ext}.{ext}", src=Path("x.jpg"), target_ext="png", n=7)
        == "7_x.jpg.png"
    )


def test_source_ext_keeps_case():
    assert render_name("{source_ext}", src=Path("a.PNG"), target_ext="webp", n=1) == "PNG"


@pytest.mark.parametrize(
    "bad",
    [
        "{stem}/{ext}",
        "{stem}\\x",
        "{size}.{ext}",
        "",
        "{",
        "{}",
        ".",
        "..",
        "{stem:{size}}",
        "{n:s}",
        "{stem!x}",
        "{n:99999999}",
    ],
)
def test_bad_template_is_invalid_options(bad):
    with pytest.raises(InvalidOptionsError) as info:
        check_name_template(bad)
    assert info.value.errors[0]["loc"] == ("name",)


def test_good_template_passes():
    check_name_template("{stem}-{n}.{ext}")
