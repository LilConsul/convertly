import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from convertly_core.optimize.ssim import compare_files, ssim, ssim_frames


def _reference() -> Image.Image:
    """A 128x128 gradient with a few shapes: enough structure for SSIM to react to."""
    x = np.linspace(0, 255, 128, dtype=np.float64)
    pixels = np.tile(x, (128, 1)).astype(np.uint8)
    image = Image.fromarray(pixels, "L")
    draw = ImageDraw.Draw(image)
    draw.ellipse((20, 20, 70, 70), fill=30)
    draw.rectangle((80, 60, 120, 110), fill=220)
    return image


def _noisy(image: Image.Image) -> Image.Image:
    rng = np.random.default_rng(1234)
    noise = rng.normal(0, 25, (image.height, image.width))
    pixels = np.clip(np.asarray(image, dtype=np.float64) + noise, 0, 255).astype(np.uint8)
    return Image.fromarray(pixels, "L")


def test_identical_images_score_one():
    image = _reference()
    assert ssim(image, image.copy()) == pytest.approx(1.0)


def test_symmetric():
    a = _reference()
    b = _noisy(a)
    assert ssim(a, b) == pytest.approx(ssim(b, a))


def test_noise_scores_lower_than_blur():
    ref = _reference()
    noisy = _noisy(ref)
    blurred = ref.filter(ImageFilter.GaussianBlur(1))
    assert ssim(ref, noisy) < ssim(ref, blurred) < 1.0


def test_known_value_constant_offset():
    a = Image.new("L", (64, 64), 100)
    b = Image.new("L", (64, 64), 110)
    c1 = (0.01 * 255) ** 2
    expected = (2 * 100 * 110 + c1) / (100**2 + 110**2 + c1)
    assert ssim(a, b) == pytest.approx(expected, abs=1e-4)


def test_transparent_pixels_do_not_count():
    a = Image.new("RGBA", (32, 32), (255, 0, 0, 0))
    b = Image.new("RGBA", (32, 32), (0, 0, 255, 0))
    for image in (a, b):
        image.paste((10, 200, 30, 255), (8, 8, 24, 24))
    assert ssim(a, b) == pytest.approx(1.0)


def test_size_mismatch_raises():
    with pytest.raises(ValueError, match="differ in size"):
        ssim(Image.new("L", (8, 8)), Image.new("L", (9, 8)))


def test_tiny_images_still_score():
    a = Image.new("L", (4, 4), 50)
    assert ssim(a, a.copy()) == pytest.approx(1.0)


def test_frames_take_the_worst():
    a = _reference()
    noisy = _noisy(a)
    assert ssim_frames([a, a], [a, noisy]) == pytest.approx(ssim(a, noisy))


def test_frame_count_mismatch_raises():
    a = _reference()
    with pytest.raises(ValueError, match="frame counts differ"):
        ssim_frames([a], [a, a])


def test_compare_files_same_image_is_one(tmp_path):
    path = tmp_path / "a.png"
    _reference().save(path)

    result = compare_files(path, path)

    assert result.score == pytest.approx(1.0)
    assert result.resized is False


def test_compare_files_resizes_second(tmp_path):
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    _reference().save(a)
    _reference().resize((64, 64), Image.Resampling.LANCZOS).save(b)

    result = compare_files(a, b)

    assert result.resized is True
    assert 0.5 < result.score < 1.0


def test_compare_files_differing_frame_counts_use_the_first_frame(tmp_path):
    a, b = tmp_path / "a.gif", tmp_path / "b.png"
    frames = [_reference(), _noisy(_reference())]
    frames[0].save(a, save_all=True, append_images=frames[1:])
    frames[0].save(b)

    assert compare_files(a, b).score > 0.9
