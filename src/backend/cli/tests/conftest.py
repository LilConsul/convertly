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
