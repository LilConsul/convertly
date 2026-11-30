import os
from typing import override

import pytest


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path, monkeypatch):
    """Run every core test in an empty cwd, with no CONVERTLY_* env and fresh caches."""
    from convertly_core.framework import requirements
    from convertly_core.settings import get_settings

    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("CONVERTLY_"):
            monkeypatch.delenv(key)
    get_settings.cache_clear()
    requirements.clear_cache()
    yield
    get_settings.cache_clear()
    requirements.clear_cache()


@pytest.fixture
def isolated_registry(monkeypatch):
    """Registrations made in the test vanish afterwards; real converters stay visible."""
    from convertly_core.framework import registry
    from convertly_core.models import jobs

    registry.classes()  # make sure real converters are loaded before copying
    monkeypatch.setattr(registry, "_by_name", dict(registry._by_name))
    monkeypatch.setattr(registry, "_by_pair", dict(registry._by_pair))
    jobs.clear_cache()
    yield
    jobs.clear_cache()


def _default_body(self, src, target, work_dir):
    from convertly_core.models.results import ConverterOutput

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
        kwargs = {}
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
def make_converter():
    """Factory for throwaway Converter subclasses (not registered)."""
    from pydantic import create_model

    from convertly_core.framework.converter import Converter

    def factory(name, sources, targets, *, requires=(), body=None, fields=None):
        run_body = body or _default_body

        class Made(Converter):
            @override
            def _convert(self, src, target, work_dir):
                return run_body(self, src, target, work_dir)

        cls = create_model(name, __base__=Made, **(fields or {}))
        cls.name = name
        cls.sources = frozenset(sources)
        cls.targets = frozenset(targets)
        cls.requires = tuple(requires)
        return cls

    return factory
