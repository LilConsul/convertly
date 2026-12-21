import asyncio
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from redis.exceptions import ConnectionError as RedisConnectionError

from convertly_api.common.errors import ApiError, ErrorCode
from convertly_api.main import create_app
from convertly_core import (
    InvalidOptionsError,
    MissingToolError,
    PasswordRequired,
    UnsupportedConversionError,
    WrongPassword,
)
from convertly_core.framework import Module, registry
from convertly_core.infra.items import worker_converters


def assert_error(response, status, code):
    assert response.status_code == status
    body = response.json()
    assert body["status_code"] == status
    assert body["trace"] == response.headers["x-request-id"]
    assert [e["code"] for e in body["errors"]] == [code] * len(body["errors"])
    assert all(e["message"] and e["more_info"] for e in body["errors"])
    return body


def test_health_lives_under_v1(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_unversioned_paths_are_gone(client):
    assert_error(client.get("/api/health"), 404, "not_found")


def test_limits_report_quotas(client, settings):
    assert client.get("/api/v1/limits").json() == {
        "max_upload_size": settings.max_upload_size,
        "file_ttl_seconds": settings.file_ttl_seconds,
        "session_storage_quota": settings.session_storage_quota,
        "max_active_conversions": settings.max_active_conversions,
        "max_batch_items": settings.max_batch_items,
        "max_batch_bytes": settings.batch_bytes_limit,
        "max_zip_uncompressed_size": settings.zip_uncompressed_limit,
        "max_zip_ratio": settings.max_zip_ratio,
        "max_open_batches": settings.max_open_batches,
        "max_input_size": int(settings.core.max_input_size),
        "max_image_pixels": settings.core.max_image_pixels,
        "max_media_duration": 3600,
        "conversion_timeout_seconds": settings.conversion_timeout_seconds,
        "queue_timeout_seconds": settings.queue_timeout_seconds,
        "rate_limits": None,
    }


def test_limits_report_rate_limits_when_on(client, settings, use_settings):
    use_settings(settings.model_copy(update={"rate_limits_enabled": True}))
    assert client.get("/api/v1/limits").json()["rate_limits"] == {
        "session": settings.rate_limit_session_per_minute,
        "upload": settings.rate_limit_upload_per_minute,
        "write": settings.rate_limit_write_per_minute,
        "read": settings.rate_limit_read_per_minute,
    }


NO_WORKER_REASON = "No running worker can do this conversion."
PNG_TO_JPG = {
    "format": "jpg",
    "label": "JPEG",
    "converter": "image",
    "available": True,
    "reason": None,
}
PNG_TO_JPG_UNAVAILABLE = {**PNG_TO_JPG, "available": False, "reason": NO_WORKER_REASON}


def targets(body, source):
    """The targets of `source`'s row in a `/formats` body."""
    return next(row["targets"] for row in body["formats"] if row["format"] == source)


def every_target(body):
    return [t for row in body["formats"] for t in row["targets"]]


def test_formats_come_from_live_workers(client, add_worker):
    add_worker("w1", "fast", ["image"])
    assert PNG_TO_JPG in targets(client.get("/api/v1/formats").json(), "png")


def test_svg_formats(client, add_worker):
    add_worker("w1", "fast", ["svg"])
    body = client.get("/api/v1/formats").json()
    for source in ("svg", "svgz"):
        assert {t["format"] for t in targets(body, source) if t["available"]} == {
            "png",
            "jpg",
            "webp",
            "pdf",
        }


def test_pdf_image_formats(client, add_worker):
    add_worker("w1", "fast", ["image_to_pdf"])
    add_worker("w2", "slow", ["pdf_to_image"])
    body = client.get("/api/v1/formats").json()
    assert {t["format"] for t in targets(body, "pdf") if t["available"]} == {
        "png",
        "jpg",
        "tiff",
        "webp",
    }
    for source in ("png", "jp2"):
        assert any(t["format"] == "pdf" and t["available"] for t in targets(body, source))


def test_formats_describe_each_source_format(client, add_worker):
    add_worker("w1", "fast", ["image"])
    png = next(r for r in client.get("/api/v1/formats").json()["formats"] if r["format"] == "png")
    assert png["category"] == "image"
    assert png["mime"] == "image/png"
    assert ".png" in png["extensions"]
    assert png["label"] == "PNG"
    assert all("label" in t for t in png["targets"])


def test_formats_list_categories_with_labels(client):
    body = client.get("/api/v1/formats").json()
    assert body["categories"][0] == {"name": "image", "label": "Image"}
    jpg = next(r for r in body["formats"] if r["format"] == "jpg")
    assert jpg["label"] == "JPEG"


def test_formats_list_every_converter_with_its_options(client):
    converters = client.get("/api/v1/formats").json()["converters"]
    image = next(c for c in converters if c["name"] == "image")
    quality = next(o for o in image["options"] if o["name"] == "quality")
    assert quality["type"] == "integer"
    assert quality["description"]
    assert quality["targets"] == ["avif", "jpg"]
    assert image["label"] == "Image"
    assert all("label" in o for c in converters for o in c["options"])


def test_formats_are_all_unavailable_without_live_workers(client):
    body = client.get("/api/v1/formats").json()
    assert PNG_TO_JPG_UNAVAILABLE in targets(body, "png")
    assert not any(t["available"] for t in every_target(body))


def test_formats_a_queue_of_unknown_workers_makes_everything_available(client, redis):
    asyncio.run(redis.hset("worker:old", mapping={"queue": "fast"}))
    found = every_target(client.get("/api/v1/formats").json())
    assert found
    assert all(t["available"] and t["reason"] is None for t in found)


def test_formats_list_a_converter_the_api_cannot_run_itself(client, add_worker, monkeypatch):
    monkeypatch.setattr(
        registry.find("png", "jpg"), "requires", (Module("no_such_module_xyz", extra="x"),)
    )
    add_worker("w1", "slow", ["image"])
    assert PNG_TO_JPG in targets(client.get("/api/v1/formats").json(), "png")


def test_formats_ignore_unknown_converter_names(client, add_worker):
    add_worker("w1", "fast", ["no-such-converter"])
    body = client.get("/api/v1/formats").json()
    assert PNG_TO_JPG_UNAVAILABLE in targets(body, "png")
    assert not any(t["available"] for t in every_target(body))


def test_worker_converters_unions_workers_of_one_queue(redis, add_worker):
    add_worker("w1", "fast", ["image"])
    add_worker("w2", "fast", ["other"])
    add_worker("w3", "slow", [])
    assert asyncio.run(worker_converters(redis)) == {
        "fast": {"image", "other"},
        "slow": set(),
    }


def test_worker_converters_mark_a_queue_with_an_older_worker_unknown(redis, add_worker):
    add_worker("w1", "fast", ["image"])
    asyncio.run(redis.hset("worker:old", mapping={"queue": "fast"}))
    add_worker("w2", "slow", ["image"])
    assert asyncio.run(worker_converters(redis)) == {"fast": None, "slow": {"image"}}


def test_worker_converters_treat_an_unreadable_field_as_unknown(redis):
    asyncio.run(redis.hset("worker:w1", mapping={"queue": "fast", "converters": "not json"}))
    assert asyncio.run(worker_converters(redis)) == {"fast": None}


@pytest.mark.usefixtures("redis_down")
def test_formats_with_redis_down_is_503(client):
    assert_error(client.get("/api/v1/formats"), 503, "service_unavailable")


def test_public_reads_never_set_a_cookie(client):
    for path in ("/api/v1/health", "/api/v1/limits", "/api/v1/formats"):
        assert "set-cookie" not in client.get(path).headers


def test_docs_stay_under_api(client):
    assert client.get("/api/docs").status_code == 200
    assert client.get("/api/openapi.json").json()["info"]["title"] == "Convertly API"


def test_method_not_allowed_uses_the_error_body(client):
    assert_error(client.post("/api/v1/health"), 405, "method_not_allowed")


def test_valid_client_request_id_is_echoed(client):
    response = client.get("/api/v1/health", headers={"X-Request-ID": "abc-123.def_4"})
    assert response.headers["x-request-id"] == "abc-123.def_4"


@pytest.mark.parametrize("bad", ["has space", "x" * 129, "semi;colon", ""])
def test_invalid_client_request_id_is_replaced_by_a_uuid4(client, bad):
    response = client.get("/api/v1/health", headers={"X-Request-ID": bad})
    assert uuid.UUID(response.headers["x-request-id"]).version == 4


def test_404_trace_matches_the_request_id(client):
    response = client.get("/api/v1/nothing", headers={"X-Request-ID": "trace-me"})
    body = assert_error(response, 404, "not_found")
    assert body["trace"] == "trace-me"


class _QualityIn(BaseModel):
    quality: int


class _Body(BaseModel):
    options: _QualityIn


@pytest.fixture
def mini(settings, use_settings):
    """A fresh app with the API's error handling and a few routes that fail on purpose."""
    use_settings(settings)  # rate limits off: this app runs no lifespan, so it has no Redis
    test_app = create_app()

    @test_app.post("/api/v1/echo")
    async def echo(body: _Body) -> _Body:
        return body

    @test_app.get("/api/v1/boom")
    async def boom() -> None:
        raise RuntimeError("secret internals /etc/passwd")

    @test_app.get("/api/v1/invalid-options")
    async def invalid_options() -> None:
        raise InvalidOptionsError(
            "bad", errors=[{"loc": ("quality",), "msg": "too big", "type": "less_than_equal"}]
        )

    @test_app.get("/api/v1/unsupported")
    async def unsupported() -> None:
        raise UnsupportedConversionError(
            "No conversion from png to mp3", source="png", target="mp3"
        )

    @test_app.get("/api/v1/missing-tool")
    async def missing_tool() -> None:
        raise MissingToolError("ffmpeg not installed")

    @test_app.get("/api/v1/password-required")
    async def password_required() -> None:
        raise PasswordRequired("This PDF requires a password.")

    @test_app.get("/api/v1/wrong-password")
    async def wrong_password() -> None:
        raise WrongPassword("The password could not open this PDF.")

    @test_app.get("/api/v1/redis-down")
    async def redis_down() -> None:
        raise RedisConnectionError("Connection refused")

    return TestClient(test_app)


def test_validation_errors_are_400_with_one_error_per_field(mini):
    response = mini.post("/api/v1/echo", json={"options": {"quality": "high"}})
    body = assert_error(response, 400, "invalid_field")
    assert body["errors"][0]["target"] == {"type": "field", "name": "options.quality"}


def test_missing_fields_are_reported(mini):
    body = assert_error(mini.post("/api/v1/echo", json={}), 400, "missing_field")
    assert body["errors"][0]["target"] == {"type": "field", "name": "options"}


def test_malformed_json_is_400(mini):
    response = mini.post(
        "/api/v1/echo", content=b"{nope", headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 400


def test_unexpected_errors_are_500_without_internals(mini):
    response = mini.get("/api/v1/boom")
    assert_error(response, 500, "internal_error")
    assert "passwd" not in response.text
    assert "RuntimeError" not in response.text


def test_invalid_options_point_at_the_option(mini):
    body = assert_error(mini.get("/api/v1/invalid-options"), 400, "invalid_options")
    assert body["errors"][0]["target"] == {"type": "field", "name": "options.quality"}


@pytest.mark.parametrize("code", ["password_required", "wrong_password"])
def test_pdf_password_errors_are_400(mini, code):
    assert_error(mini.get(f"/api/v1/{code.replace('_', '-')}"), 400, code)


def test_unsupported_conversion_is_400(mini):
    body = assert_error(mini.get("/api/v1/unsupported"), 400, "unsupported")
    assert body["errors"][0]["message"].startswith(
        "No conversion from png to mp3. png converts to:"
    )
    assert body["errors"][0]["target"] == {"type": "field", "name": "targets.0"}


def test_missing_tool_is_501(mini):
    assert_error(mini.get("/api/v1/missing-tool"), 501, "missing_tool")


def test_redis_unavailable_is_503_with_retry_after(mini):
    response = mini.get("/api/v1/redis-down")
    assert_error(response, 503, "service_unavailable")
    assert int(response.headers["retry-after"]) > 0


def test_openapi_has_no_422_and_lists_error_codes(client):
    schema = client.get("/api/openapi.json").json()
    for path, operations in schema["paths"].items():
        assert path.startswith("/api/v1/")
        for operation in operations.values():
            assert "422" not in operation["responses"]
    assert "HTTPValidationError" not in schema["components"]["schemas"]
    codes = schema["components"]["schemas"]["ErrorCode"]["enum"]
    assert {"invalid_field", "not_found", "session_expired", "service_unavailable"} <= set(codes)
    assert '"422"' not in json.dumps(schema)


def set_workers(redis, **queues):
    for worker, queue in queues.items():
        asyncio.run(redis.hset(f"worker:{worker}", mapping={"queue": queue}))


def test_ready_needs_a_worker_per_queue_and_free_disk(
    client, redis, storage, settings, monkeypatch
):
    set_workers(redis, w1="fast", w2="slow")
    monkeypatch.setattr(storage, "free_space", lambda: settings.min_free_space)

    response = client.get("/api/v1/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "redis": True,
        "storage": True,
        "disk": True,
        "workers": 2,
        "queues": {"fast": 1, "slow": 1},
    }


def test_ready_without_a_slow_worker_is_503(client, redis, storage, settings, monkeypatch):
    set_workers(redis, w1="fast")
    monkeypatch.setattr(storage, "free_space", lambda: settings.min_free_space)

    response = client.get("/api/v1/ready")

    body = assert_error(response, 503, "service_unavailable")
    assert [e["message"] for e in body["errors"]] == ["No worker is live on the slow queue."]
    assert int(response.headers["retry-after"]) > 0


def test_ready_with_low_disk_is_503(client, redis, storage, settings, monkeypatch):
    set_workers(redis, w1="fast", w2="slow")
    monkeypatch.setattr(storage, "free_space", lambda: settings.min_free_space - 1)

    body = assert_error(client.get("/api/v1/ready"), 503, "service_unavailable")

    assert [e["message"] for e in body["errors"]] == ["Storage is almost full."]


def test_ready_when_free_space_fails_is_503(client, redis, storage, monkeypatch):
    set_workers(redis, w1="fast", w2="slow")

    def broken():
        raise OSError("gone")

    monkeypatch.setattr(storage, "free_space", broken)

    body = assert_error(client.get("/api/v1/ready"), 503, "service_unavailable")

    assert [e["message"] for e in body["errors"]] == ["Storage is almost full."]


def test_ready_without_a_worker_names_both_queues(client):
    body = assert_error(client.get("/api/v1/ready"), 503, "service_unavailable")

    assert [e["message"] for e in body["errors"]] == [
        "No worker is live on the fast queue.",
        "No worker is live on the slow queue.",
    ]


@pytest.mark.usefixtures("redis_down")
def test_ready_with_redis_down_is_503(client):
    response = client.get("/api/v1/ready")
    body = assert_error(response, 503, "service_unavailable")
    assert any("Redis" in e["message"] for e in body["errors"])


def test_every_error_code_has_its_http_error_class():
    def subclasses(cls):
        for sub in cls.__subclasses__():
            yield sub
            yield from subclasses(sub)

    raised = {sub.code for sub in subclasses(ApiError)}
    # Starlette answers a wrong method itself; the handler only names its code.
    routed = {ErrorCode.METHOD_NOT_ALLOWED}

    assert set(ErrorCode) - routed <= raised


def test_formats_filter_by_source(client):
    body = client.get("/api/v1/formats", params={"source": "png"}).json()
    assert [r["format"] for r in body["formats"]] == ["png"]


def test_formats_filter_by_group_and_converter(client):
    body = client.get("/api/v1/formats", params={"group": "image", "converter": "webp"}).json()
    assert body["formats"]
    assert {t["converter"] for t in every_target(body)} == {"webp"}
    assert [c["name"] for c in body["converters"]] == ["webp"]


def test_formats_filter_with_no_match_is_empty(client):
    response = client.get("/api/v1/formats", params={"group": "audio", "converter": "webp"})
    assert response.status_code == 200
    assert response.json()["formats"] == []


def test_formats_blank_filter_means_no_filter(client):
    everything = client.get("/api/v1/formats").json()["formats"]
    response = client.get("/api/v1/formats", params={"group": "", "source": "  "})
    assert response.status_code == 200
    assert response.json()["formats"] == everything


@pytest.mark.parametrize(
    ("param", "noun"),
    [("source", "format"), ("target", "format"), ("group", "category"), ("converter", "converter")],
)
def test_formats_unknown_filter_names_what_it_was_looking_for(client, param, noun):
    body = assert_error(
        client.get("/api/v1/formats", params={param: "imgae"}), 400, "invalid_field"
    )
    [error] = body["errors"]
    assert error["message"].startswith(f"Unknown {noun} `imgae` in `{param}`.")
    assert error["target"] == {"type": "parameter", "name": param}


def test_formats_unknown_filter_without_suggestions_has_no_hint(client):
    response = client.get("/api/v1/formats", params={"group": "zzzzzzzz"})
    body = assert_error(response, 400, "invalid_field")
    assert body["errors"][0]["message"] == "Unknown category `zzzzzzzz` in `group`."


def test_formats_unknown_filters_are_400_per_parameter(client):
    response = client.get("/api/v1/formats", params={"source": "pgn", "group": "imgae"})
    body = assert_error(response, 400, "invalid_field")
    assert [e["target"] for e in body["errors"]] == [
        {"type": "parameter", "name": "source"},
        {"type": "parameter", "name": "group"},
    ]
    assert "`pgn`" in body["errors"][0]["message"]
    assert "png" in body["errors"][0]["message"]
