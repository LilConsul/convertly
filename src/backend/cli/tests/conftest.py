import pytest
from click.testing import CliRunner

from convertly_cli.main import cli

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402


def run(*args, **kwargs):
    return CliRunner().invoke(cli, list(map(str, args)), **kwargs)


@pytest.fixture
def png(tmp_path):
    p = tmp_path / "photo.png"
    Image.new("RGB", (8, 8), "red").save(p)
    return p


@pytest.fixture
def make_converter():
    """Factory for throwaway Converter subclasses (not registered)."""
    from typing import override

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


def _default_body(_self, _src, target, work_dir):
    from convertly_core.framework.models import ConverterOutput

    out = work_dir / f"out.{target}"
    out.write_bytes(b"data")
    return ConverterOutput(files=[out])
