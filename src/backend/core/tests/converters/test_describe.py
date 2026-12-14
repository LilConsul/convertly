import pytest

from convertly_core.converters.image import ImageConverter

pytest.importorskip("PIL")


def test_describe_phone_photo(make_image):
    path = make_image("p.jpg", size=(40, 30), exif={274: 6, 34853: {1: "N"}})

    details = ImageConverter.describe_file(path)

    assert list(details)[:3] == ["Dimensions", "Colour mode", "Bit depth"]
    assert details["Dimensions"] == "40 \u00d7 30"
    assert details["Colour mode"] == "RGB"
    assert details["Bit depth"] == "8"
    assert details["EXIF"] == "yes"
    assert "6" in details["Orientation"]
    assert details["GPS"] == "present"
    assert details["Colour profile"] == "none"


def test_describe_without_exif_omits_orientation_and_gps(make_image):
    details = ImageConverter.describe_file(make_image("p.png"))

    assert details["EXIF"] == "no"
    assert "Orientation" not in details
    assert "GPS" not in details
    assert "Frames" not in details


def test_describe_animated_gif_frames(make_image):
    assert ImageConverter.describe_file(make_image("a.gif", frames=3))["Frames"] == "3"


def test_describe_unreadable_returns_empty(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image at all")

    assert ImageConverter.describe_file(bad) == {}
    assert ImageConverter.describe_file(tmp_path / "missing.png") == {}
