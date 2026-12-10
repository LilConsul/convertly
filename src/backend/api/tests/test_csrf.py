"""The CSRF header rule: cookie-authenticated writes need `X-Requested-With`."""

import pytest
from fastapi.testclient import TestClient

from convertly_api.main import app, create_app

pytestmark = pytest.mark.usefixtures("client")  # the app on fake Redis and storage

PNG_FILES = {"file": ("a.png", b"x", "application/octet-stream")}


def cookie_client() -> TestClient:
    """A plain client (no default header) holding a session cookie."""
    plain = TestClient(app)
    assert plain.get("/api/v1/session").status_code == 200
    assert "convertly_session" in plain.cookies
    return plain


def test_cookie_post_without_header_is_403():
    plain = cookie_client()

    response = plain.post("/api/v1/files", files=PNG_FILES, headers={"X-Request-ID": "csrf-1"})

    assert response.status_code == 403
    body = response.json()
    assert body["errors"][0]["code"] == "csrf_header_missing"
    assert response.headers["X-Request-ID"] == "csrf-1"
    assert body["trace"] == "csrf-1"


def test_refusal_reads_no_body():
    plain = cookie_client()

    def exploding():
        raise AssertionError("the body was read")
        yield b""  # pragma: no cover - makes this a generator

    response = plain.post("/api/v1/files", content=exploding())

    assert response.status_code == 403


def test_cookie_delete_without_header_is_403():
    plain = cookie_client()

    response = plain.delete("/api/v1/files/abc")

    assert response.status_code == 403
    assert response.json()["errors"][0]["code"] == "csrf_header_missing"


def test_cookie_post_with_header_passes(make_png):
    plain = cookie_client()

    response = plain.post(
        "/api/v1/files",
        files={"file": ("a.png", make_png(), "application/octet-stream")},
        headers={"X-Requested-With": "x"},
    )

    assert response.status_code == 201


def test_bearer_post_without_header_passes(make_png):
    token = TestClient(app).post("/api/v1/sessions").json()["token"]
    bearer = TestClient(app)

    response = bearer.post(
        "/api/v1/files",
        files={"file": ("a.png", make_png(), "application/octet-stream")},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 201


def test_cookie_with_basic_authorization_is_still_403():
    plain = cookie_client()

    response = plain.post(
        "/api/v1/files", files=PNG_FILES, headers={"Authorization": "Basic dXNlcjpwYXNz"}
    )

    assert response.status_code == 403


def test_post_without_cookie_passes_the_check():
    assert TestClient(app).post("/api/v1/sessions").status_code == 201


def test_get_with_cookie_needs_no_header():
    plain = cookie_client()

    assert plain.get("/api/v1/conversions").status_code == 200


def test_empty_bearer_does_not_exempt():
    plain = cookie_client()

    response = plain.post("/api/v1/files", files=PNG_FILES, headers={"Authorization": "Bearer "})

    assert response.status_code == 403


def test_empty_header_value_is_refused():
    plain = cookie_client()

    response = plain.post("/api/v1/files", files=PNG_FILES, headers={"X-Requested-With": ""})

    assert response.status_code == 403


def test_refusal_carries_cors_headers(settings, use_settings):
    use_settings(settings.model_copy(update={"cors_origins": ["https://app.example"]}))
    cors_client = TestClient(create_app())  # the CORS origins are read when the app is built
    cors_client.cookies.set("convertly_session", "x", path="/api")

    response = cors_client.post(
        "/api/v1/files", files=PNG_FILES, headers={"Origin": "https://app.example"}
    )

    assert response.status_code == 403
    assert response.headers["access-control-allow-origin"] == "https://app.example"
