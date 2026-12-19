"""GET /v1/converters and /v1/converters/{name}: the registry with live-worker availability."""

from http import HTTPStatus

import pytest
from tests.test_foundation import assert_error

from convertly_api.common.urls import API_V1
from convertly_core.framework import registry
from convertly_core.infra.items import NO_WORKER_REASON

URL = f"{API_V1}/converters"


def by_name(body, name):
    return next(c for c in body["converters"] if c["name"] == name)


def check_image_summary(entry):
    assert entry["label"] == "Image"
    assert entry["categories"] == ["image"]
    assert "png" in entry["sources"]
    assert "jpg" in entry["targets"]
    assert entry["queue"] == "fast"
    assert entry["href"] == f"{API_V1}/converters/image"


def test_list_converters_in_registration_order(client):
    response = client.get(URL)
    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert [c["name"] for c in body["converters"]] == [c.name for c in registry.classes()]
    check_image_summary(by_name(body, "image"))


def test_converters_follow_live_workers(client, add_worker):
    add_worker("w1", "fast", ["image"])
    body = client.get(URL).json()
    assert by_name(body, "image")["available"] is True
    assert by_name(body, "image")["reason"] is None
    assert by_name(body, "webp")["available"] is False
    assert by_name(body, "webp")["reason"] == NO_WORKER_REASON


def test_get_converter_has_the_raw_options_schema(client):
    response = client.get(f"{URL}/image")
    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["options_schema"] == registry.describe("image")
    check_image_summary(body)


def test_pdf_password_is_discoverable_as_write_only(client):
    response = client.get(f"{URL}/pdf_unlock")
    assert response.status_code == HTTPStatus.OK
    password = response.json()["options_schema"]["properties"]["password"]
    assert any(
        branch.get("format") == "password" and branch.get("writeOnly") is True
        for branch in password["anyOf"]
    )


def test_unknown_converter_is_404(client):
    assert_error(client.get(f"{URL}/nope"), 404, "not_found")


@pytest.mark.usefixtures("redis_down")
def test_converters_with_redis_down_is_503(client):
    assert_error(client.get(URL), 503, "service_unavailable")
    assert_error(client.get(f"{URL}/image"), 503, "service_unavailable")


@pytest.mark.usefixtures("redis_down")
def test_unknown_converter_is_404_even_with_redis_down(client):
    assert_error(client.get(f"{URL}/nope"), 404, "not_found")


def test_converters_need_no_session(client):
    assert "set-cookie" not in client.get(URL).headers
