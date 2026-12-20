"""A local server with a small wheel that stands in for the ffmpeg one."""

import hashlib
import io
import threading
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import override

import pytest

from convertly_cli.install import installer
from convertly_cli.install.builds import Build

PROGRAM = b"new ffmpeg"


class _Quiet(SimpleHTTPRequestHandler):
    @override
    def log_message(self, format, *args):
        pass


def wheel(member="imageio_ffmpeg/binaries/ffmpeg-test-v9.0.2"):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("imageio_ffmpeg/__init__.py", "")
        archive.writestr("imageio_ffmpeg/binaries/README.md", "about")
        archive.writestr(member, PROGRAM)
    return data.getvalue()


@pytest.fixture
def serve(tmp_path):
    """Serve bytes; returns the `Build` that describes them."""
    folder = tmp_path / "served"
    folder.mkdir()
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(folder)))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def add(data, name="ffmpeg.whl"):
        (folder / name).write_bytes(data)
        url = f"http://127.0.0.1:{server.server_port}/{name}"
        return Build(url, len(data), hashlib.sha256(data).hexdigest(), "9.0.2")

    yield add
    server.shutdown()
    server.server_close()


@pytest.fixture
def runs(monkeypatch):
    """The stand-in cannot really run: record the attempts and say it works."""
    calls = []
    monkeypatch.setattr(installer, "check_runs", calls.append)
    return calls


@pytest.fixture
def empty_path(tmp_path, monkeypatch):
    """A PATH without ffmpeg."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    return folder
