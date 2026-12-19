import pytest
from fastapi.testclient import TestClient

from convertly_api.main import app

PUBLIC = {
    "health",
    "ready",
    "limits",
    "formats",
    "queue",
    "list_converters",
    "get_converter",
    "create_token_session",
    "download_shared",
}
SESSION_SECURITY = [{"SessionToken": []}, {"SessionCookie": []}]

pytestmark = pytest.mark.usefixtures("client")  # the app on fake Redis and storage


def _operations():
    for methods in app.openapi()["paths"].values():
        yield from methods.values()


def test_both_session_schemes_are_declared():
    schemes = app.openapi()["components"]["securitySchemes"]

    assert schemes["SessionToken"] == {
        "type": "http",
        "scheme": "bearer",
        "description": schemes["SessionToken"]["description"],
    }
    assert schemes["SessionCookie"]["type"] == "apiKey"
    assert schemes["SessionCookie"]["in"] == "cookie"
    assert schemes["SessionCookie"]["name"] == "convertly_session"


def test_routes_that_read_a_session_list_both_schemes():
    for operation in _operations():
        if operation["operationId"] in PUBLIC:
            continue
        assert operation.get("security") == SESSION_SECURITY, operation["operationId"]


def test_public_reads_and_token_creation_need_no_security():
    for operation in _operations():
        if operation["operationId"] in PUBLIC:
            assert "security" not in operation, operation["operationId"]


def test_docs_page_adds_the_csrf_header_to_every_request():
    response = TestClient(app).get("/api/docs")

    assert response.status_code == 200
    assert 'requestInterceptor: (request) => { request.headers["X-Requested-With"]' in response.text
    assert "url: '/api/openapi.json'" in response.text


def test_docs_page_is_not_in_the_schema():
    assert "/api/docs" not in app.openapi()["paths"]


def test_a_write_with_the_docs_header_and_a_cookie_passes_the_csrf_guard():
    plain = TestClient(app)
    plain.get("/api/v1/session")  # the browser's cookie

    response = plain.post(
        "/api/v1/conversions",
        json={"file_id": "missing", "targets": ["jpg"]},
        headers={"X-Requested-With": "swagger-ui"},
    )

    assert response.status_code == 404  # past the guard: the file is unknown


def test_bearer_token_from_the_docs_authorizes_without_the_header():
    token = TestClient(app).post("/api/v1/sessions").json()["token"]
    bearer = TestClient(app, headers={"Authorization": f"Bearer {token}"})

    response = bearer.post("/api/v1/conversions", json={"file_id": "missing", "targets": ["jpg"]})

    assert response.status_code == 404
    assert "set-cookie" not in response.headers
