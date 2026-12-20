import os
import struct
import subprocess
import sys
from typing import Any, override

import pytest


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path, monkeypatch):
    """Run every core test in an empty cwd, with no CONVERTLY_* env and fresh caches."""
    from convertly_core.core_settings import get_settings
    from convertly_core.framework import requirements

    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("CONVERTLY_"):
            monkeypatch.delenv(key)
    get_settings.cache_clear()
    requirements.clear_cache()
    yield
    get_settings.cache_clear()
    requirements.clear_cache()


@pytest.fixture(autouse=True)
def _restore_pillow_pixel_limit(monkeypatch):
    """Converters set Pillow's global pixel limit; give every test the original back."""
    try:
        from PIL import Image
    except ImportError:
        return
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", Image.MAX_IMAGE_PIXELS)


@pytest.fixture
def use_core_settings(monkeypatch):
    """Swap the ``core_settings`` singleton for a test.

    Modules import it with ``from convertly_core.core_settings import core_settings``, so every
    loaded convertly module holding it gets the replacement; monkeypatch restores them afterwards.
    """
    from convertly_core.core_settings import CoreSettings

    def install(replacement):
        for name, module in list(sys.modules.items()):
            if name.startswith("convertly_") and isinstance(
                getattr(module, "core_settings", None), CoreSettings
            ):
                monkeypatch.setattr(module, "core_settings", replacement)

    return install


@pytest.fixture
def isolated_registry(monkeypatch):
    """An empty registry for the test; the real one is restored afterwards."""
    from convertly_core.framework import registry

    registry.classes()  # load real converters now, so _load() won't refill the empty registry
    monkeypatch.setattr(registry, "_by_name", {})
    monkeypatch.setattr(registry, "_by_pair", {})
    return


def _default_body(_self, _src, target, work_dir):
    from convertly_core.framework.models import ConverterOutput

    out = work_dir / f"out.{target}"
    out.write_bytes(b"data")
    return ConverterOutput(files=[out])


@pytest.fixture
def make_image(tmp_path):
    """Write a small image with Pillow; the format comes from the file extension."""
    from PIL import Image

    def factory(name="in.png", size=(8, 8), mode="RGB", color=(255, 0, 0), frames=1, exif=None):
        path = tmp_path / name
        im = Image.new(mode, size, color)
        kwargs: dict[str, Any] = {}
        if exif:
            ex = Image.Exif()
            for tag, value in exif.items():
                ex[tag] = value
            kwargs["exif"] = ex
        if frames > 1:
            extra = [Image.new(mode, size, (0, 0, 255 * i // frames)) for i in range(1, frames)]
            kwargs |= {"save_all": True, "append_images": extra}
        im.save(path, **kwargs)
        return path

    return factory


@pytest.fixture
def make_psd(tmp_path):
    """An 8x8 PSD with a red composite and a hidden blue layer."""
    plane = bytes(64)
    full = b"\xff" * 64
    records = []
    for flags, name in ((0, b"Red"), (2, b"Blue")):
        channels = b"".join(struct.pack(">HI", channel, 66) for channel in range(3))
        extra = bytes(8) + bytes((len(name),)) + name  # empty mask and blending ranges
        extra += bytes(-len(extra) % 4)  # layer name padded to a multiple of four bytes
        records.append(
            struct.pack(">4iH", 0, 0, 8, 8, 3)
            + channels
            + struct.pack(">8s4BI", b"8BIMnorm", 255, 0, flags, 0, len(extra))
            + extra
        )
    pixels = b"".join(b"\x00\x00" + band for band in (full, plane, plane, plane, plane, full))
    layers = struct.pack(">h", len(records)) + b"".join(records) + pixels
    layer_and_mask = struct.pack(">I", len(layers)) + layers + bytes(4)
    header = struct.pack(">4sH6xHIIHH", b"8BPS", 1, 3, 8, 8, 8, 3)
    path = tmp_path / "image.psd"
    path.write_bytes(
        header
        + struct.pack(">III", 0, 0, len(layer_and_mask))
        + layer_and_mask
        + b"\x00\x00"
        + full
        + plane
        + plane
    )
    return path


@pytest.fixture
def make_converter():
    """Factory for throwaway Converter subclasses (not registered)."""
    from pydantic import create_model

    from convertly_core.framework.converter import Converter

    def factory(name, sources, targets, *, requires=(), body=None, fields=None):
        run_body = body or _default_body

        class Made(Converter):
            @override
            def _convert(self, src, source, target, work_dir):
                return run_body(self, src, target, work_dir)

        cls = create_model(name, __base__=Made, **(fields or {}))
        cls.name = name
        cls.sources = frozenset(sources)
        cls.targets = frozenset(targets)
        cls.requires = tuple(requires)
        return cls

    return factory


@pytest.fixture
def ffmpeg():
    """The ffmpeg of this machine: from PATH, or installed with `convertly install ffmpeg`."""
    from convertly_core.framework.programs import locate

    found = locate("ffmpeg")
    if found is None:
        pytest.skip("ffmpeg is not installed")
    return found.path


@pytest.fixture
def run_ffmpeg(ffmpeg):
    """Run ffmpeg to prepare a sample; fails the test when ffmpeg does."""

    def run(*args):
        subprocess.run([ffmpeg, "-y", "-v", "error", "-nostdin", *args], check=True)

    return run


@pytest.fixture
def make_video(tmp_path, run_ffmpeg):
    """Write a test video with a moving picture and a tone; the format comes from the extension."""

    def factory(name="in.mp4", *, seconds=5, size="320x240", audio=True, args=()):
        path = tmp_path / name
        inputs = ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate=25"]
        if audio:
            inputs += ["-f", "lavfi", "-i", "sine"]
        run_ffmpeg(*inputs, "-t", str(seconds), *args, f"file:{path}")
        return path

    return factory
