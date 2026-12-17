import asyncio
import hashlib
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from convertly_api.main import app
from convertly_api.shares import service
from convertly_core.infra import keys
from convertly_core.infra.functions import call
from convertly_core.infra.records import ConversionRecord, FileRecord, now_ms
from convertly_core.infra.scripts import START, SUCCEED, start_args, succeed_args
from integration_tests.conftest import browser_client

SHARED = "/api/v1/shared/"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def png(make_png):
    return make_png()


def _convert(client, png):
    uploaded = client.post("/api/v1/files", files={"file": ("cat.png", png)}).json()
    body = {"file_id": uploaded["id"], "targets": ["jpg"], "options": {}}
    return client.post("/api/v1/conversions", json=body).json()


def _succeed(redis, conv_id, sha256, *, result_expires_at=None):
    """Finish a conversion the way the worker does; the result reuses the upload's blob."""
    now = now_ms()
    conv = ConversionRecord.from_hash(conv_id, run(redis.hgetall(keys.conv(conv_id))))
    script_keys, argv = start_args(conv, attempt=1, worker="w1", now=now)
    run(call(redis, START, script_keys, argv))
    result = FileRecord(
        id=f"r{conv_id}",
        owner=conv.owner,
        name="cat.jpg",
        size=3,
        format="jpg",
        sha256=sha256,
        created_at=now,
        expires_at=result_expires_at or conv.expires_at,
        kind="result",
    )
    script_keys, argv = succeed_args(conv, result, worker="w1", now=now, report=None)
    assert run(call(redis, SUCCEED, script_keys, argv)) == 1
    return result


@pytest.fixture
def succeeded_conversion(client, redis, png):
    conv = _convert(client, png)
    _succeed(redis, conv["id"], hashlib.sha256(png).hexdigest())
    return conv


def share(client, conv_id, body=None):
    url = f"/api/v1/conversions/{conv_id}/share"
    return client.post(url) if body is None else client.post(url, json=body)


def anonymous() -> TestClient:
    return TestClient(app)


def test_share_and_download(client, succeeded_conversion, png):
    before = now_ms()
    response = share(client, succeeded_conversion["id"])

    assert response.status_code == 201
    shared = response.json()
    assert shared["url"].startswith(SHARED)
    expires_ms = datetime.fromisoformat(shared["expires_at"]).timestamp() * 1000
    assert before + 600_000 - 1000 <= expires_ms <= now_ms() + 600_000 + 1000

    download = anonymous().get(shared["url"])

    assert download.status_code == 200
    assert download.content == png
    assert download.headers["etag"] == f'"{hashlib.sha256(png).hexdigest()}"'
    assert download.headers["referrer-policy"] == "no-referrer"
    assert download.headers["cache-control"] == "private, no-store"
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.headers["content-disposition"].startswith("attachment;")
    assert 'filename="cat.jpg"' in download.headers["content-disposition"]
    assert "set-cookie" not in download.headers


def test_shared_download_ignores_a_session_cookie(client, succeeded_conversion):
    url = share(client, succeeded_conversion["id"]).json()["url"]

    stranger = anonymous()
    stranger.cookies.set("convertly_session", "forged.value")

    download = stranger.get(url)

    assert download.status_code == 200
    assert "set-cookie" not in download.headers


def test_shared_304_and_range(client, succeeded_conversion, png):
    url = share(client, succeeded_conversion["id"]).json()["url"]
    etag = f'"{hashlib.sha256(png).hexdigest()}"'

    cached = anonymous().get(url, headers={"If-None-Match": etag})
    part = anonymous().get(url, headers={"Range": "bytes=0-9"})

    assert cached.status_code == 304
    assert cached.content == b""
    assert cached.headers["etag"] == etag
    assert cached.headers["cache-control"] == "private, no-store"
    assert cached.headers["referrer-policy"] == "no-referrer"
    assert part.status_code == 206
    assert part.content == png[:10]
    assert part.headers["content-range"] == f"bytes 0-9/{len(png)}"


def test_shared_range_outside_the_file_is_416(client, succeeded_conversion, png):
    url = share(client, succeeded_conversion["id"]).json()["url"]

    response = anonymous().get(url, headers={"Range": f"bytes={len(png) + 10}-"})

    assert response.status_code == 416


def test_ttl_capped_by_result_expiry(client, redis, png):
    conv = _convert(client, png)
    result = _succeed(
        redis, conv["id"], hashlib.sha256(png).hexdigest(), result_expires_at=now_ms() + 100_000
    )

    response = share(client, conv["id"], {"ttl_seconds": 86400})

    assert response.status_code == 201
    expires_at = datetime.fromisoformat(response.json()["expires_at"])
    assert expires_at.timestamp() * 1000 == pytest.approx(result.expires_at, abs=1)


def test_ttl_is_taken_from_the_body(client, succeeded_conversion):
    before = now_ms()

    response = share(client, succeeded_conversion["id"], {"ttl_seconds": 60})

    expires_ms = datetime.fromisoformat(response.json()["expires_at"]).timestamp() * 1000
    assert before + 60_000 - 1000 <= expires_ms <= now_ms() + 60_000 + 1000


def test_expired_link_404(client, succeeded_conversion, monkeypatch):
    url = share(client, succeeded_conversion["id"], {"ttl_seconds": 60}).json()["url"]
    later = now_ms() + 61_000
    monkeypatch.setattr(service, "now_ms", lambda: later)

    response = anonymous().get(url)

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "not_found"


def test_tampered_token_404(client, succeeded_conversion):
    url = share(client, succeeded_conversion["id"]).json()["url"]
    flipped = url[:-1] + ("A" if url[-1] != "A" else "B")

    response = anonymous().get(flipped)

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "not_found"


@pytest.mark.usefixtures("client")
@pytest.mark.parametrize("token", ["x", "a.b", "%C3%A9.%C3%A9"])
def test_garbage_token_404(token):
    assert anonymous().get(f"{SHARED}{token}").status_code == 404


def test_session_token_is_not_a_share_token(client):
    client.get("/api/v1/session")
    credential = client.cookies["convertly_session"]

    response = anonymous().get(f"{SHARED}{credential}")

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "not_found"


def test_share_with_result_gone_is_404_file(client, succeeded_conversion, redis):
    result_id = client.get(succeeded_conversion["href"]).json()["result"]["file_id"]
    run(redis.delete(keys.file(result_id)))

    response = share(client, succeeded_conversion["id"])

    assert response.status_code == 404
    error = response.json()["errors"][0]
    assert error["code"] == "not_found"
    assert "File" in error["message"]


def test_not_succeeded_is_409(client, png):
    conv = _convert(client, png)

    response = share(client, conv["id"])

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "result_not_ready"


@pytest.mark.usefixtures("client")
def test_other_session_is_404(succeeded_conversion):
    response = share(browser_client(), succeeded_conversion["id"])

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "not_found"


def test_unknown_conversion_is_404(client):
    assert share(client, "nope").status_code == 404


def test_shared_after_result_deleted(client, succeeded_conversion):
    url = share(client, succeeded_conversion["id"]).json()["url"]
    result_id = client.get(succeeded_conversion["href"]).json()["result"]["file_id"]
    assert client.delete(f"/api/v1/files/{result_id}").status_code == 204

    response = anonymous().get(url)

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "not_found"


def test_shared_after_result_expired(client, succeeded_conversion, redis):
    url = share(client, succeeded_conversion["id"]).json()["url"]
    result_id = client.get(succeeded_conversion["href"]).json()["result"]["file_id"]
    run(redis.hset(keys.file(result_id), "expires_at", "1"))

    assert anonymous().get(url).status_code == 404


def test_shared_after_conversion_gone(client, succeeded_conversion, redis):
    url = share(client, succeeded_conversion["id"]).json()["url"]
    run(redis.delete(keys.conv(succeeded_conversion["id"])))

    assert anonymous().get(url).status_code == 404


@pytest.mark.parametrize("ttl", [59, 86401])
def test_ttl_bounds(client, succeeded_conversion, ttl):
    response = share(client, succeeded_conversion["id"], {"ttl_seconds": ttl})

    assert response.status_code == 400
    error = response.json()["errors"][0]
    assert error["code"] == "invalid_field"
    assert error["target"]["name"] == "ttl_seconds"


@pytest.mark.parametrize("ttl", [60, 86400])
def test_ttl_bounds_are_inclusive(client, succeeded_conversion, ttl):
    assert share(client, succeeded_conversion["id"], {"ttl_seconds": ttl}).status_code == 201


def test_default_ttl_follows_the_setting(client, succeeded_conversion, settings, use_settings):
    use_settings(settings.model_copy(update={"share_link_ttl_seconds": 120}))
    before = now_ms()

    response = share(client, succeeded_conversion["id"])

    expires_ms = datetime.fromisoformat(response.json()["expires_at"]).timestamp() * 1000
    assert before + 120_000 - 1000 <= expires_ms <= now_ms() + 120_000 + 1000
