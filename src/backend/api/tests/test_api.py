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
