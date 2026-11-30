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


def test_run_passes_reload_and_log_level_from_settings(monkeypatch):
    import uvicorn

    from convertly_api import main
    from convertly_core.settings import Settings

    calls: list[dict[str, object]] = []
    monkeypatch.setattr(uvicorn, "run", lambda *_args, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(main, "settings", Settings(api_reload=True, log_level="DEBUG"))

    main.run()

    assert calls[0]["reload"] is True
    assert calls[0]["log_level"] == "debug"


def test_formats_include_image():
    rows = TestClient(app).get("/api/formats").json()
    assert {"source": "png", "target": "jpg", "converter": "image"} in rows
