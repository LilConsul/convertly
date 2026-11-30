from fastapi.testclient import TestClient

from convertly_api.main import app
from convertly_core.settings import settings


def test_health():
    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_limits_reports_settings():
    response = TestClient(app).get("/api/limits")
    assert response.json() == {
        "max_upload_size": settings.max_upload_size,
        "file_ttl_seconds": settings.file_ttl_seconds,
    }


def test_docs_live_under_api_prefix():
    client = TestClient(app)
    assert client.get("/api/docs").status_code == 200
    assert client.get("/api/redoc").status_code == 200
    assert client.get("/api/openapi.json").json()["info"]["title"] == "Convertly API"
    assert client.get("/docs").status_code == 404
