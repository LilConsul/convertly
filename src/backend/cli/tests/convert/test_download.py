"""Links as input, against a server on this machine."""

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import override

import pytest

from cli.tests.conftest import run, run_main
from convertly_cli.convert import command, download
from convertly_cli.convert.download import fetch, is_url, url_name
from convertly_core.core_settings import CoreSettings
from convertly_core.errors import InputTooLargeError, InvalidInputError

Image = pytest.importorskip("PIL.Image")


def _png_bytes():
    out = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(out, "PNG")
    return out.getvalue()


PNG = _png_bytes()


class Site:
    """A local server: `pages` maps a path to (status, headers, body)."""

    def __init__(self, port):
        self.root = f"http://127.0.0.1:{port}"
        self.pages = {}
        self.asked = []


@pytest.fixture
def site(monkeypatch):
    for var in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("no_proxy", "*")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            found.asked.append(self.path)
            status, headers, body = found.pages.get(self.path, (404, {}, b""))
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        @override
        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    found = Site(server.server_port)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    yield found
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def here(tmp_path, monkeypatch):
    """The current folder, empty."""
    folder = tmp_path / "here"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


@pytest.fixture
def temp(tmp_path, here, monkeypatch):  # noqa: ARG001 - makes it the current folder
    """The folder links are downloaded to."""
    folder = tmp_path / "temp"
    monkeypatch.setattr(command, "core_settings", CoreSettings(temp_dir=folder))
    return folder


def get(url, folder, limit=10_000):
    return fetch(url, folder, limit=limit, progress=lambda _p: None)


@pytest.mark.parametrize(
    ("arg", "expected"),
    [
        ("https://a.b/c.png", True),
        ("HTTP://a.b", True),
        ("ftp://a.b/c.png", False),
        ("photo.png", False),
        ("https.png", False),
    ],
)
def test_is_url(arg, expected):
    assert is_url(arg) is expected


@pytest.mark.parametrize(
    ("url", "name"),
    [
        ("https://a.b/x/photo.jpg?w=1#top", "photo.jpg"),
        ("https://a.b/my%20caf%C3%A9.png", "my café.png"),
        ("https://a.b/", "download"),
        ("https://a.b", "download"),
        ("https://a.b/..", "download"),
        ("https://a.b/..%2F..%2Fevil.png", "evil.png"),
        ("https://a.b/con.png", "_con.png"),
        (f"https://a.b/{'x' * 300}.png", f"{'x' * 80}.png"),
        ("https://[broken/photo.png", "download"),
    ],
)
def test_url_name(url, name):
    assert url_name(url) == name


def test_a_link_is_converted_into_the_current_folder(site, temp, here):
    site.pages["/photo.png?size=big&v=[1]*"] = (200, {}, PNG)
    site.pages["/photo.png?size=big&v=%5B1%5D*"] = (200, {}, PNG)
    r = run(f"{site.root}/photo.png?size=big&v=[1]*", "-t", "jpg")
    assert r.exit_code == 0, r.output
    assert r.stdout.startswith("photo.png -> photo.jpg")
    assert [p.name for p in here.iterdir()] == ["photo.jpg"]
    assert list(temp.iterdir()) == []


@pytest.mark.usefixtures("temp")
def test_output_folder_options_and_json(site, tmp_path):
    site.pages["/photo.png"] = (200, {}, PNG)
    args = ("-t", "jpg", "--quality", "50", "-o", tmp_path / "out", "--name", "{stem}-x")
    r = run(f"{site.root}/photo.png", *args, "--json")
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["output"] == str(tmp_path / "out" / "photo-x.jpg")


def test_dry_run_writes_nothing(site, temp, here):
    site.pages["/photo.png"] = (200, {}, PNG)
    r = run(f"{site.root}/photo.png", "-t", "jpg", "--dry-run")
    assert r.exit_code == 0, r.output
    assert "output: photo.jpg" in r.stdout
    assert list(here.iterdir()) == []
    assert list(temp.iterdir()) == []


@pytest.mark.usefixtures("temp")
def test_an_existing_result_is_kept(site, here):
    site.pages["/photo.png"] = (200, {}, PNG)
    existing = here / "photo.jpg"
    existing.write_bytes(b"mine")
    assert run(f"{site.root}/photo.png", "-t", "jpg").exit_code == 3
    assert existing.read_bytes() == b"mine"


@pytest.mark.usefixtures("temp")
def test_update_compares_with_the_servers_time(site):
    site.pages["/photo.png"] = (200, {"Last-Modified": "Wed, 01 Jan 2020 00:00:00 GMT"}, PNG)
    link = f"{site.root}/photo.png"
    assert run(link, "-t", "jpg").exit_code == 0
    r = run(link, "-t", "jpg", "--update")
    assert r.exit_code == 0
    assert "is up to date" in r.stdout


@pytest.mark.parametrize("extra", [["other.png"], ["--replace"], ["http://127.0.0.1:9/b.png"]])
@pytest.mark.usefixtures("temp")
def test_what_a_link_cannot_be_combined_with(site, extra):
    r = run(f"{site.root}/photo.png", *extra, "-t", "jpg")
    assert r.exit_code == 2, r.output
    assert "link" in r.stderr
    assert site.asked == []


@pytest.mark.usefixtures("temp")
def test_replace_with_a_link_points_to_overwrite(site, here):
    site.pages["/photo.png"] = (200, {}, PNG)
    existing = here / "photo.jpg"
    existing.write_bytes(b"old")
    link = f"{site.root}/photo.png"
    assert "pass --overwrite" in run(link, "-t", "jpg", "--replace").stderr
    assert run(link, "-t", "jpg", "--overwrite").exit_code == 0
    assert existing.read_bytes() != b"old"


@pytest.mark.parametrize("before", [True, False])
@pytest.mark.usefixtures("temp")
def test_a_typo_is_reported_before_the_download(site, before):
    link, typo = [f"{site.root}/photo.png?a=1"], ["--qualty", "80"]
    r = run(*(typo + link if before else link + typo), "-t", "jpg")
    assert r.exit_code == 2
    assert "--quality" in r.stderr
    assert site.asked == []


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ('attachment; filename="../../up.png"', "up.png"),
        ("attachment; filename*=UTF-8''caf%C3%A9.png", "café.png"),
        ('attachment; filename="caf\u00c3\u00a9.png"', "café.png"),
        ('attachment; filename=""', "download"),
    ],
)
def test_the_name_the_server_gives(site, tmp_path, header, name):
    site.pages["/get"] = (200, {"Content-Disposition": header}, PNG)
    assert get(f"{site.root}/get", tmp_path) == tmp_path / name


def test_the_name_after_a_redirect(site, tmp_path):
    site.pages["/photo.png"] = (302, {"Location": "/blob"}, b"")
    site.pages["/short"] = (302, {"Location": "/real.png"}, b"")
    site.pages["/blob"] = site.pages["/real.png"] = (200, {}, PNG)
    assert get(f"{site.root}/photo.png", tmp_path).name == "photo.png"
    assert get(f"{site.root}/short", tmp_path).name == "real.png"


def test_other_letters_and_spaces_are_encoded(site, tmp_path):
    site.pages["/caf%C3%A9%20%20a.png?q=%C3%A9"] = (200, {}, PNG)
    assert get(f"{site.root}/café%20 a.png?q=é", tmp_path).read_bytes() == PNG


def test_a_declared_size_over_the_limit_is_refused_unread(site, tmp_path):
    site.pages["/big.png"] = (200, {"Content-Length": "20000"}, b"")
    with pytest.raises(InputTooLargeError, match=r"big\.png is .*; the limit is "):
        get(f"{site.root}/big.png", tmp_path)


def test_an_undeclared_size_stops_at_the_limit(site, tmp_path, monkeypatch):
    monkeypatch.setattr(download, "_CHUNK", 1000)
    site.pages["/big.png"] = (200, {}, b"x" * 50_000)
    with pytest.raises(InputTooLargeError):
        get(f"{site.root}/big.png", tmp_path)
    assert (tmp_path / "big.png").stat().st_size <= 10_000


def test_the_limit_is_the_setting(site, temp, monkeypatch):
    monkeypatch.setattr(command, "core_settings", CoreSettings(temp_dir=temp, max_input_size=10))
    site.pages["/photo.png"] = (200, {"Content-Length": str(len(PNG))}, PNG)
    r = run(f"{site.root}/photo.png", "-t", "jpg")
    assert r.exit_code == 3
    assert "the limit is" in r.stderr
    assert list(temp.iterdir()) == []


def test_a_download_that_breaks_off_fails(site, tmp_path):
    site.pages["/cut.png"] = (200, {"Content-Length": "500"}, b"x" * 100)
    with pytest.raises(InvalidInputError, match="broke off"):
        get(f"{site.root}/cut.png", tmp_path)


@pytest.mark.usefixtures("temp")
def test_a_server_error_names_the_status_and_never_the_query(site):
    r = run(f"{site.root}/gone.png?token=secret", "-t", "jpg")
    assert r.exit_code == 3
    assert "cannot download gone.png: 127.0.0.1 answered 404 Not Found" in r.stderr
    assert "secret" not in r.output


def test_a_slow_server_times_out(site, tmp_path, monkeypatch):
    release = threading.Event()

    class Slow:
        def get(self, *_args):
            release.wait(10)
            return 404, {}, b""

    site.pages = Slow()
    monkeypatch.setattr(download, "TIMEOUT_SECONDS", 0.2)
    try:
        with pytest.raises(InvalidInputError, match="took too long"):
            get(f"{site.root}/a.png", tmp_path)
    finally:
        release.set()


def test_a_web_page_says_so(site, tmp_path):
    site.pages["/photo"] = (200, {}, b"\n<!DOCTYPE HTML><p>hi")
    with pytest.raises(InvalidInputError, match="web page"):
        get(f"{site.root}/photo", tmp_path)


@pytest.mark.parametrize("target", ["file:///etc/passwd", "ftp://127.0.0.1/x.png"])
def test_a_redirect_never_leaves_the_web(site, tmp_path, target):
    site.pages["/a.png"] = (302, {"Location": target}, b"")
    with pytest.raises(InvalidInputError):
        get(f"{site.root}/a.png", tmp_path)


@pytest.mark.parametrize(
    "url", ["http://", "http://a.b:port/x", "http://[a/x", "http://me:pw@a.b/x.png"]
)
def test_bad_links(tmp_path, url):
    with pytest.raises(InvalidInputError, match="link") as caught:
        get(url, tmp_path)
    assert "pw" not in str(caught.value)


def test_ctrl_c_during_a_download_leaves_nothing(site, temp, monkeypatch):
    def stop(_url, folder, **_kwargs):
        (folder / "half.png").write_bytes(b"x")
        raise KeyboardInterrupt

    monkeypatch.setattr(command, "fetch", stop)
    assert run_main(f"{site.root}/photo.png", "-t", "jpg").exit_code == 130
    assert list(temp.iterdir()) == []
