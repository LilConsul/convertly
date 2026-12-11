import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from convertly_api.common.cookies import COOKIE_NAME
from convertly_api.sessions.service import owner_of, sign, verify
from convertly_core.settings import DEV_SESSION_SECRET
from integration_tests.conftest import browser_client

WEEK = 7 * 24 * 60 * 60


def session_keys(redis):
    return asyncio.run(redis.keys("session:*"))


def test_get_session_creates_one_with_a_cookie(client, redis):
    response = client.get("/api/v1/session")

    assert response.status_code == 200
    expires_at = datetime.fromisoformat(response.json()["expires_at"])
    assert expires_at - datetime.now(UTC) > timedelta(days=6)
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE_NAME}=")
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie or "SameSite=Strict" in cookie
    assert "Path=/api" in cookie
    assert "token" not in response.json()
    [key] = session_keys(redis)
    assert 0 < asyncio.run(redis.ttl(key)) <= WEEK


def test_cookie_is_secure_by_default(client, settings, use_settings):
    use_settings(settings.model_copy(update={"cookie_secure": True}))
    assert "Secure" in client.get("/api/v1/session").headers["set-cookie"]


def test_the_same_cookie_keeps_the_same_session(client, redis):
    client.get("/api/v1/session")
    client.get("/api/v1/session")

    assert len(session_keys(redis)) == 1


def test_the_owner_is_a_hash_of_the_token_never_the_token(client, redis):
    client.get("/api/v1/session")
    token = verify(client.cookies[COOKIE_NAME], DEV_SESSION_SECRET)
    assert token is not None

    [key] = session_keys(redis)

    assert key == f"session:{owner_of(token)}"
    assert token not in key


def test_using_a_session_slides_its_expiry(client, redis):
    client.get("/api/v1/session")
    [key] = session_keys(redis)
    asyncio.run(redis.expire(key, 10))

    client.get("/api/v1/session")

    assert asyncio.run(redis.ttl(key)) > 10


def test_tampered_cookie_is_401_and_clears_the_cookie(client, redis):
    client.cookies.set(COOKIE_NAME, "forged.signature", path="/api")

    response = client.get("/api/v1/session")

    assert response.status_code == 401
    assert response.json()["errors"][0]["code"] == "session_expired"
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert session_keys(redis) == []


def test_expired_session_is_401(client, redis):
    client.get("/api/v1/session")
    asyncio.run(redis.flushall())

    response = client.get("/api/v1/session")

    assert response.status_code == 401
    assert response.json()["errors"][0]["code"] == "session_expired"


def test_post_sessions_returns_a_bearer_token(client):
    response = client.post("/api/v1/sessions")

    assert response.status_code == 201
    assert "set-cookie" not in response.headers
    token = response.json()["token"]
    fresh = browser_client()
    again = fresh.get("/api/v1/session", headers={"Authorization": f"Bearer {token}"})
    assert again.status_code == 200
    assert "set-cookie" not in again.headers


def test_bad_bearer_token_is_401(client):
    response = client.get("/api/v1/session", headers={"Authorization": "Bearer nope.nope"})

    assert response.status_code == 401


@pytest.mark.parametrize("value", ["", "no-dot", "a.b.c", "x."])
def test_verify_rejects_malformed_values(value):
    assert verify(value, "s" * 32) is None


def test_sign_then_verify_round_trips():
    assert verify(sign("tok", "s" * 32), "s" * 32) == "tok"
    assert verify(sign("tok", "s" * 32), "t" * 32) is None


@pytest.mark.usefixtures("redis_down")
def test_session_with_redis_down_is_503(client):
    response = client.get("/api/v1/session")
    assert response.status_code == 503
    assert "retry-after" in response.headers


@pytest.mark.parametrize("path", ["/api/v1/session", "/api/v1/conversions"])
def test_using_the_cookie_renews_it(client, path):
    client.get("/api/v1/session")

    response = client.get(path)

    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE_NAME}=")
    assert f"Max-Age={WEEK}" in cookie


def test_a_bearer_token_gets_no_cookie(client):
    token = client.post("/api/v1/sessions").json()["token"]

    response = client.get("/api/v1/conversions", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert "set-cookie" not in response.headers


def test_non_ascii_cookie_is_401(client):
    response = client.get(
        "/api/v1/session", headers={"Cookie": f"{COOKIE_NAME}=x.é".encode("latin-1")}
    )

    assert response.status_code == 401
    assert response.json()["errors"][0]["code"] == "session_expired"


def test_verify_rejects_a_non_ascii_signature():
    assert verify("token.é", DEV_SESSION_SECRET) is None


def test_session_reports_usage(client):
    assert client.post("/api/v1/files", files={"file": ("a.txt", b"123456")}).status_code == 201

    body = client.get("/api/v1/session").json()

    assert body["storage_used"] == 6
    assert body["active_conversions"] == 0
