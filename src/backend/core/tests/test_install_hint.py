import json
import subprocess
import sys
from importlib import metadata

import pytest

from convertly_core import install_hint

CHECKOUT = "make install-cli, or uv sync in src/backend"
EDITABLE = json.dumps({"url": "file:///D:/code/convertly", "dir_info": {"editable": True}})


class FakeDist:
    def __init__(self, direct_url):
        self.direct_url = direct_url

    def read_text(self, _name):
        return self.direct_url


@pytest.fixture
def env(tmp_path, monkeypatch):
    """An environment that is not a checkout; `sys.prefix` is an empty folder."""
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(metadata, "distribution", lambda _: FakeDist(None))
    return tmp_path


@pytest.mark.parametrize(
    ("marker", "hint"),
    [
        ("uv-receipt.toml", "uv tool install --python 3.14 --reinstall convertly-cli"),
        ("pipx_metadata.json", "pipx reinstall convertly-cli"),
        (None, "python -m pip install --force-reinstall convertly-cli"),
    ],
)
def test_hint_matches_the_installer(env, marker, hint):
    if marker is not None:
        (env / marker).touch()
    assert install_hint.reinstall_command() == hint


def test_editable_uv_tool_is_a_checkout(env, monkeypatch):
    (env / "uv-receipt.toml").touch()
    monkeypatch.setattr(metadata, "distribution", lambda _: FakeDist(EDITABLE))
    assert install_hint.reinstall_command() == CHECKOUT


@pytest.mark.parametrize("raw", ["not json", "[]", "{}", '{"dir_info": {"editable": true}}'])
@pytest.mark.usefixtures("env")
def test_damaged_metadata_is_not_editable(monkeypatch, raw):
    monkeypatch.setattr(metadata, "distribution", lambda _: FakeDist(raw))
    assert install_hint.editable_source("convertly-core") is None
    assert install_hint.reinstall_command().startswith("python -m pip")


@pytest.mark.usefixtures("env")
def test_missing_metadata_still_gives_a_hint(monkeypatch):
    def missing(name):
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "distribution", missing)
    assert install_hint.reinstall_command().startswith("python -m pip")


def test_needs_only_the_standard_library():
    code = (
        "import sys, convertly_core.install_hint;"
        "bad = {'pydantic', 'PIL', 'click'} & set(sys.modules);"
        "assert not bad, bad"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
