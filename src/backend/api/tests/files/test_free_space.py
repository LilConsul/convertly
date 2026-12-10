"""The free-disk-space check before an upload: refused before the body is read."""

import pytest

from convertly_core.settings import Settings

MIN_FREE = 1000
MAX_UPLOAD = 500
BOUNDARY = "space-boundary"
MULTIPART = {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        storage_dir=tmp_path / "storage",
        cookie_secure=False,
        rate_limits_enabled=False,
        min_free_space=MIN_FREE,
        max_upload_size=MAX_UPLOAD,
    )


def exploding():
    raise AssertionError("the body was read")
    yield b""  # pragma: no cover - makes this a generator


def set_free(monkeypatch, storage, free):
    monkeypatch.setattr(storage, "free_space", lambda: free)


def assert_storage_full(response):
    assert response.status_code == 503
    assert response.json()["errors"][0]["code"] == "storage_full"
    assert response.headers["Retry-After"] == "5"


def test_low_space_is_503_before_body(client, storage, monkeypatch, caplog):
    set_free(monkeypatch, storage, MIN_FREE + 10)

    response = client.post(
        "/api/v1/files", content=exploding(), headers={**MULTIPART, "Content-Length": "11"}
    )

    assert_storage_full(response)
    assert str(MIN_FREE + 10) in caplog.text


def test_enough_space_passes(client, storage, monkeypatch):
    set_free(monkeypatch, storage, MIN_FREE + MAX_UPLOAD)

    response = client.post("/api/v1/files", files={"file": ("a.txt", b"hello!", "text/plain")})

    assert response.status_code == 201


def test_chunked_upload_uses_max_size(client, storage, monkeypatch):
    set_free(monkeypatch, storage, MIN_FREE + MAX_UPLOAD - 1)

    response = client.post("/api/v1/files", content=exploding(), headers=MULTIPART)

    assert_storage_full(response)


def test_chunked_upload_with_room_for_max_size_is_read(client, storage, monkeypatch):
    set_free(monkeypatch, storage, MIN_FREE + MAX_UPLOAD)

    # Past the check the body is read, so the exploding generator fires (an unhandled 500).
    response = client.post("/api/v1/files", content=exploding(), headers=MULTIPART)

    assert response.status_code == 500


def test_storage_full_is_documented(client):
    schema = client.get("/api/openapi.json").json()
    responses = schema["paths"]["/api/v1/files"]["post"]["responses"]
    assert "503" in responses
    assert "storage_full" in schema["components"]["schemas"]["ErrorCode"]["enum"]
