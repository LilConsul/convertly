"""Rate limits: buckets per session and per IP, counted in Redis before routing."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from convertly_api.common.middleware import rate_limit as ratelimit
from convertly_api.common.middleware.rate_limit import bucket_of, client_key, limit_for
from convertly_api.main import app
from convertly_core.infra.records import now_ms
from convertly_core.settings import Settings


def exploding():
    raise AssertionError("the body was read")
    yield b""  # pragma: no cover - makes this a generator


@pytest.fixture
def limited(client, settings, use_settings):
    """The client with a session cookie, then limits on: 3 reads and 2 uploads per minute."""
    assert client.get("/api/v1/session").status_code == 200  # made before the limits count
    use_settings(
        settings.model_copy(
            update={
                "rate_limits_enabled": True,
                "rate_limit_read_per_minute": 3,
                "rate_limit_upload_per_minute": 2,
            }
        )
    )
    return client


@pytest.fixture
def limited_sessions(client, settings, use_settings):
    """Limits on, 2 new sessions per minute per IP."""
    use_settings(
        settings.model_copy(
            update={"rate_limits_enabled": True, "rate_limit_session_per_minute": 2}
        )
    )
    return client


def fresh_client() -> TestClient:
    """A browser client with no cookie."""
    return TestClient(app, headers={"X-Requested-With": "test"})


def new_token() -> str:
    token = TestClient(app).post("/api/v1/sessions").json()["token"]
    assert isinstance(token, str)
    return token


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def counters(redis) -> dict[str, str]:
    async def read() -> dict[str, str]:
        return {key: await redis.get(key) for key in await redis.keys("ratelimit:*")}

    return asyncio.run(read())


@pytest.mark.parametrize(
    ("method", "path", "ctype", "bucket"),
    [
        ("POST", "/api/v1/sessions", "", "session"),
        ("POST", "/api/v1/files", "multipart/form-data; boundary=x", "upload"),
        ("POST", "/api/v1/conversions", "multipart/form-data; boundary=x", "upload"),
        ("POST", "/api/v1/conversions", "application/json", "write"),
        ("DELETE", "/api/v1/files/abc", "", "write"),
        ("PUT", "/api/v1/anything", "", "write"),
        ("GET", "/api/v1/conversions", "", "read"),
        ("GET", "/api/v1/unknown", "", "read"),
        ("GET", "/api/v1/health", "", None),
        ("GET", "/api/v1/ready", "", None),
        ("OPTIONS", "/api/v1/files", "", None),
        ("GET", "/assets/app.js", "", None),
    ],
)
def test_bucket_of(method, path, ctype, bucket):
    assert bucket_of(method, path, ctype) == bucket


@pytest.mark.parametrize(
    ("bucket", "per_session", "per_ip"),
    [("session", 10, 10), ("upload", 30, 60), ("write", 60, 120), ("read", 600, 1200)],
)
def test_limit_for_defaults(bucket, per_session, per_ip, use_settings):
    use_settings(Settings(_env_file=None))
    assert limit_for(bucket, "session") == per_session
    assert limit_for(bucket, "ip") == per_ip


def test_ip_key_normalisation():
    assert client_key("2001:db8:1:2:aaaa::1") == client_key("2001:db8:1:2:bbbb::9")
    assert client_key("2001:db8:1:2::1") != client_key("2001:db8:1:3::1")
    assert client_key("::ffff:10.0.0.1") == "10.0.0.1"
    assert client_key("10.0.0.1") == "10.0.0.1"
    assert client_key(None) == "unknown"


def test_headers_on_success(limited):
    r = limited.get("/api/v1/formats")

    assert r.status_code == 200
    assert r.headers["X-RateLimit-Limit"] == "3"
    assert r.headers["X-RateLimit-Remaining"] == "2"
    assert 0 < int(r.headers["X-RateLimit-Reset"]) <= 60


def test_over_limit_is_429(limited):
    for _ in range(3):
        assert limited.get("/api/v1/formats").status_code == 200

    r = limited.get("/api/v1/formats", headers={"X-Request-ID": "rl-1"})

    assert r.status_code == 429
    body = r.json()
    assert body["errors"][0]["code"] == "rate_limited"
    assert body["trace"] == "rl-1"
    assert r.headers["X-Request-ID"] == "rl-1"
    assert int(r.headers["Retry-After"]) == int(r.headers["X-RateLimit-Reset"])
    assert 0 < int(r.headers["Retry-After"]) <= 60
    assert r.headers["X-RateLimit-Limit"] == "3"
    assert r.headers["X-RateLimit-Remaining"] == "0"


def test_upload_refused_before_body(limited, make_png):
    token = new_token()
    for color in ((255, 0, 0), (0, 255, 0)):
        files = {"file": ("a.png", make_png(color), "application/octet-stream")}
        assert limited.post("/api/v1/files", files=files, headers=bearer(token)).status_code == 201

    r = limited.post(
        "/api/v1/files",
        content=exploding(),
        headers={**bearer(token), "Content-Type": "multipart/form-data; boundary=x"},
    )

    assert r.status_code == 429
    assert r.json()["errors"][0]["code"] == "rate_limited"


def test_session_and_ip_counted_separately(limited):
    first, second, third = new_token(), new_token(), new_token()
    for token in (first, second):
        for _ in range(3):  # each session's own 3, the IP's 6 in total
            assert limited.get("/api/v1/formats", headers=bearer(token)).status_code == 200

    over_session = limited.get("/api/v1/formats", headers=bearer(first))
    over_ip = limited.get("/api/v1/formats", headers=bearer(third))

    assert over_session.status_code == 429
    assert over_session.headers["X-RateLimit-Limit"] == "3"
    assert over_ip.status_code == 429
    assert over_ip.headers["X-RateLimit-Limit"] == "6"
    assert over_ip.headers["X-RateLimit-Remaining"] == "0"


@pytest.mark.usefixtures("limited")
def test_request_without_session_counted_by_ip():
    anonymous = TestClient(app)
    for _ in range(6):
        r = anonymous.get("/api/v1/formats")
        assert r.status_code == 200
        assert r.headers["X-RateLimit-Limit"] == "6"

    assert anonymous.get("/api/v1/formats").status_code == 429


def test_shared_download_counted_by_ip_only(limited, redis):
    limited.get("/api/v1/shared/nope")

    counted = counters(redis)
    assert [key for key in counted if key.startswith("ratelimit:session:")] == []
    assert [key for key in counted if key.startswith("ratelimit:ip:") and ":read:" in key]


@pytest.mark.usefixtures("limited")
def test_forged_cookie_counted_by_ip(redis):
    forged = TestClient(app)
    forged.cookies.set("convertly_session", "x.y", path="/api")

    r = forged.get("/api/v1/conversions")

    assert r.status_code == 401
    assert r.headers["X-RateLimit-Limit"] == "6"
    counted = counters(redis)
    assert [key for key in counted if key.startswith("ratelimit:session:")] == []
    assert [value for key, value in counted.items() if ":read:" in key] == ["1"]


def test_new_window_resets(limited, monkeypatch):
    for _ in range(3):
        limited.get("/api/v1/formats")
    assert limited.get("/api/v1/formats").status_code == 429

    later = now_ms() + 60_000
    monkeypatch.setattr(ratelimit, "now_ms", lambda: later)

    r = limited.get("/api/v1/formats")
    assert r.status_code == 200
    assert r.headers["X-RateLimit-Remaining"] == "2"


def test_hit_repairs_a_counter_without_expiry(redis):
    key = "ratelimit:ip:127.0.0.1:read:1"
    asyncio.run(redis.set(key, "4"))

    async def hit_once():
        return await ratelimit.hit(redis, [(key, 10)], now_ms=60_001)

    verdict = asyncio.run(hit_once())

    assert verdict.remaining == 5
    assert 0 < asyncio.run(redis.pttl(key)) <= ratelimit.WINDOW_MS


def test_csrf_refusal_not_counted(limited, redis):
    plain = TestClient(app)
    plain.cookies = limited.cookies
    before = counters(redis)

    r = plain.post("/api/v1/files", files={"file": ("a.png", b"x", "application/octet-stream")})

    assert r.status_code == 403
    assert r.json()["errors"][0]["code"] == "csrf_header_missing"
    assert counters(redis) == before


def test_disabled_by_setting(client):
    for _ in range(5):
        r = client.get("/api/v1/formats")
        assert r.status_code == 200
        assert "X-RateLimit-Limit" not in r.headers
        assert "X-RateLimit-Remaining" not in r.headers
        assert "X-RateLimit-Reset" not in r.headers


def test_unlimited_paths_have_no_headers(limited):
    for _ in range(5):
        r = limited.get("/api/v1/health")
        assert r.status_code == 200
        assert "X-RateLimit-Limit" not in r.headers


def test_redis_down_is_503(limited, redis_server):
    redis_server.connected = False  # after `limited` made its session

    r = limited.get("/api/v1/formats")

    assert r.status_code == 503
    assert r.json()["errors"][0]["code"] == "service_unavailable"
    assert r.headers["Retry-After"] == "5"


@pytest.mark.usefixtures("limited_sessions")
def test_sessions_created_by_writes_are_counted():
    for _ in range(2):
        assert fresh_client().get("/api/v1/session").status_code == 200

    r = fresh_client().get("/api/v1/session")

    assert r.status_code == 429
    assert "convertly_session" not in r.cookies
    assert r.json()["errors"][0]["code"] == "rate_limited"
    assert r.headers["X-RateLimit-Limit"] == "2"
    assert r.headers["X-RateLimit-Remaining"] == "0"
    assert 0 < int(r.headers["Retry-After"]) <= 60


@pytest.mark.usefixtures("limited_sessions")
def test_resumed_session_not_counted():
    browser = fresh_client()
    for _ in range(5):
        assert browser.get("/api/v1/session").status_code == 200


@pytest.mark.usefixtures("limited_sessions")
def test_post_sessions_counted_once():
    for _ in range(2):
        assert fresh_client().post("/api/v1/sessions").status_code == 201

    assert fresh_client().post("/api/v1/sessions").status_code == 429


@pytest.mark.usefixtures("client")
def test_new_sessions_not_counted_when_disabled():
    for _ in range(12):
        assert fresh_client().get("/api/v1/session").status_code == 200
