"""The build backend of tools/lua picks a binary each platform can run, and checks that it starts."""

import hashlib
import importlib.util
import io
import subprocess
import zipfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "tools" / "lua" / "backend.py"


@pytest.fixture
def backend():
    spec = importlib.util.spec_from_file_location("lua_tools_backend", BACKEND)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def archive():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as file:
        file.writestr("selene", b"binary")
    return buffer.getvalue()


@pytest.fixture
def config(archive):
    sha256 = hashlib.sha256(archive).hexdigest()
    assets = {
        "Darwin-arm64": {"file": "new.zip", "sha256": sha256},
        "Darwin-x86_64": {"url": "https://old.test/", "file": "old.zip", "sha256": sha256},
    }
    return {"tool": {"lua-tools": {"selene": {"url": "https://new.test/", "assets": assets}}}}


@pytest.fixture
def mac(backend, archive, monkeypatch):
    """Pretend to be a Mac where every binary starts; returns the list of URLs downloaded."""
    urls = []

    def urlopen(url, **_):
        urls.append(url)
        return io.BytesIO(archive)

    monkeypatch.setattr(backend.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(backend.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(backend.subprocess, "run", lambda *_, **__: None)
    return urls


@pytest.mark.parametrize(
    ("machine", "url"),
    [("arm64", "https://new.test/new.zip"), ("x86_64", "https://old.test/old.zip")],
)
def test_an_asset_can_come_from_another_release(backend, config, mac, monkeypatch, machine, url):
    monkeypatch.setattr(backend.platform, "machine", lambda: machine)
    assert backend._binaries(config) == {"selene": b"binary"}
    assert mac == [url]


@pytest.mark.usefixtures("mac")
@pytest.mark.parametrize(
    "error",
    [OSError(86, "Bad CPU type in executable"), subprocess.CalledProcessError(1, "selene")],
)
def test_a_binary_that_does_not_start_fails_the_build(backend, config, monkeypatch, error):
    def run(*_, **__):
        raise error

    monkeypatch.setattr(backend.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(backend.subprocess, "run", run)
    with pytest.raises(RuntimeError, match=r"new\.zip.*does not run on Darwin-arm64"):
        backend._binaries(config)


def test_no_tool_ships_one_mac_binary_for_both_architectures(backend):
    """A single-architecture build cannot serve both (Selene 0.27.1 and later are arm64 only)."""
    for tool, spec in backend._config()["tool"]["lua-tools"].items():
        assets = spec["assets"]
        assert assets["Darwin-x86_64"]["sha256"] != assets["Darwin-arm64"]["sha256"], tool
