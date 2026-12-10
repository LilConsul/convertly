"""`POST /conversions` with the file itself: upload and submit in one multipart request."""

import asyncio
import base64
import hashlib

import pytest

URL = "/api/v1/conversions"
BOUNDARY = "OneShot"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def png(make_png):
    return make_png()


def one_shot(client, png, *, data=None, headers=None):
    fields = {"targets": "jpg"} if data is None else data
    return client.post(URL, files={"file": ("cat.png", png)}, data=fields, headers=headers or {})


def multipart(*parts):
    """A multipart body with the parts in the given order: (name, value, filename or None)."""
    out = b""
    for name, value, filename in parts:
        disposition = f'form-data; name="{name}"'
        if filename is not None:
            disposition += f'; filename="{filename}"'
        out += f"--{BOUNDARY}\r\nContent-Disposition: {disposition}\r\n\r\n".encode()
        out += value + b"\r\n"
    return out + f"--{BOUNDARY}--\r\n".encode()


def post_raw(client, content, **headers):
    headers = {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}", **headers}
    return client.post(URL, content=content, headers=headers)


def conversions(redis):
    return [k for k in run(redis.keys("conv:*")) if not k.endswith(":events")]


def nothing_stored(redis, storage):
    assert run(redis.keys("file:*")) == []
    assert conversions(redis) == []
    assert [p for p in storage.root.rglob("*") if p.is_file()] == []


def test_one_shot_queues_the_conversion(client, png, redis):
    response = one_shot(client, png, data={"targets": "jpg", "options": '{"quality": 80}'})

    assert response.status_code == 202
    body = response.json()
    assert response.headers["location"] == f"{URL}/{body['id']}"
    assert int(response.headers["retry-after"]) >= 1
    assert body["target"] == "jpg"
    assert body["options"] == {"quality": 80}
    (source,) = client.get("/api/v1/files", params={"id": body["source"]["file_id"]}).json()[
        "items"
    ]
    assert source["name"] == "cat.png"
    assert source["sha256"] == hashlib.sha256(png).hexdigest()
    assert run(redis.smembers(f"file:{source['id']}:pins")) == {body["id"]}


def test_one_shot_fields_after_the_file(client, png):
    content = multipart(
        ("file", png, "cat.png"), ("targets", b"jpg", None), ("options", b'{"quality": 70}', None)
    )

    response = post_raw(client, content)

    assert response.status_code == 202
    assert response.json()["target"] == "jpg"
    assert response.json()["options"] == {"quality": 70}


def test_one_shot_targets_as_a_json_array(client, png):
    response = one_shot(client, png, data={"targets": '["jpg"]'})

    assert response.status_code == 202
    assert response.json()["target"] == "jpg"


def test_one_shot_reuses_an_uploaded_file(client, png):
    uploaded = client.post("/api/v1/files", files={"file": ("cat.png", png)}).json()

    response = one_shot(client, png)

    assert response.status_code == 202
    assert response.json()["source"]["file_id"] == uploaded["id"]


def test_one_shot_with_two_targets_is_400_before_storing(client, png, redis, storage):
    content = multipart(
        ("targets", b"jpg", None), ("targets", b"gif", None), ("file", png, "a.png")
    )

    response = post_raw(client, content)

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "batch_not_supported"
    nothing_stored(redis, storage)


def test_one_shot_with_a_two_target_array_is_400(client, png, redis, storage):
    content = multipart(("targets", b'["jpg", "gif"]', None), ("file", png, "a.png"))

    response = post_raw(client, content)

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "batch_not_supported"
    nothing_stored(redis, storage)


def test_one_shot_without_targets_is_400_and_keeps_the_file(client, png):
    response = one_shot(client, png, data={})

    assert response.status_code == 400
    error = response.json()["errors"][0]
    assert error["code"] == "missing_field"
    assert error["target"] == {"type": "field", "name": "targets"}
    found = client.get("/api/v1/files", params={"sha256": hashlib.sha256(png).hexdigest()})
    assert len(found.json()["items"]) == 1


@pytest.mark.parametrize("options", ["{not json", "[1, 2]", '"text"'])
def test_one_shot_bad_options_json_is_400(client, png, redis, storage, options):
    content = multipart(("targets", b"jpg", None), ("options", options.encode(), None))
    content = content.removesuffix(f"--{BOUNDARY}--\r\n".encode())
    content += multipart(("file", png, "a.png"))

    response = post_raw(client, content)

    assert response.status_code == 400
    error = response.json()["errors"][0]
    assert error["code"] == "invalid_options"
    assert error["target"] == {"type": "field", "name": "options"}
    nothing_stored(redis, storage)


def test_one_shot_invalid_option_value_is_400(client, png):
    response = one_shot(client, png, data={"targets": "jpg", "options": '{"quality": 500}'})

    assert response.status_code == 400
    assert response.json()["errors"][0]["target"] == {"type": "field", "name": "options.quality"}


def test_one_shot_unsupported_target_keeps_the_file(client, png, redis):
    response = one_shot(client, png, data={"targets": "mp3"})

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "unsupported"
    found = client.get("/api/v1/files", params={"sha256": hashlib.sha256(png).hexdigest()})
    assert [item["name"] for item in found.json()["items"]] == ["cat.png"]
    assert conversions(redis) == []


def test_one_shot_idempotent_retry_returns_the_same_conversion(client, png, redis):
    headers = {"Idempotency-Key": "drop-1"}

    first = one_shot(client, png, headers=headers)
    again = one_shot(client, png, headers=headers)

    assert first.status_code == again.status_code == 202
    assert again.json()["id"] == first.json()["id"]
    assert len(conversions(redis)) == 1


def test_one_shot_same_key_other_target_is_409(client, png):
    headers = {"Idempotency-Key": "drop-2"}

    one_shot(client, png, headers=headers)
    other = one_shot(client, png, data={"targets": "gif"}, headers=headers)

    assert other.status_code == 409
    assert other.json()["errors"][0]["code"] == "idempotency_key_reused"


def test_one_shot_checks_content_digest(client, png, redis, storage):
    wrong = base64.b64encode(hashlib.sha256(b"other").digest()).decode()
    right = base64.b64encode(hashlib.sha256(png).digest()).decode()

    refused = one_shot(client, png, headers={"Content-Digest": f"sha-256=:{wrong}:"})

    assert refused.status_code == 400
    assert refused.json()["errors"][0]["code"] == "digest_mismatch"
    nothing_stored(redis, storage)
    accepted = one_shot(client, png, headers={"Content-Digest": f"sha-256=:{right}:"})
    assert accepted.status_code == 202


def test_one_shot_malformed_content_digest_is_400(client, png):
    response = one_shot(client, png, headers={"Content-Digest": "sha-256=nope"})

    assert response.status_code == 400
    assert response.json()["errors"][0]["target"] == {"type": "header", "name": "Content-Digest"}


def test_one_shot_without_a_file_part_is_400(client):
    response = post_raw(client, multipart(("targets", b"jpg", None)))

    assert response.status_code == 400
    assert response.json()["errors"][0]["target"] == {"type": "field", "name": "file"}


def test_one_shot_over_the_size_limit_is_413(client, settings, use_settings):
    use_settings(settings.model_copy(update={"max_upload_size": 10}))

    response = post_raw(client, multipart(("targets", b"jpg", None), ("file", b"x" * 64, "a")))

    assert response.status_code == 413


def test_json_submit_still_works_and_validates(client, png):
    uploaded = client.post("/api/v1/files", files={"file": ("cat.png", png)}).json()

    ok = client.post(URL, json={"file_id": uploaded["id"], "targets": ["jpg"]})
    missing = client.post(URL, json={"targets": ["jpg"]})
    malformed = client.post(URL, content=b"{not json", headers={"Content-Type": "application/json"})

    assert ok.status_code == 202
    assert missing.status_code == 400
    assert missing.json()["errors"][0]["code"] == "missing_field"
    assert missing.json()["errors"][0]["target"] == {"type": "field", "name": "file_id"}
    assert malformed.status_code == 400
    assert malformed.json()["errors"][0]["code"] == "invalid_request"


def test_other_content_type_is_400(client):
    response = client.post(URL, content=b"jpg", headers={"Content-Type": "text/plain"})

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "invalid_request"


def test_one_shot_with_two_options_parts_is_400(client, png):
    content = multipart(
        ("targets", b"jpg", None), ("options", b"{}", None), ("options", b"{}", None)
    )
    content = content.removesuffix(f"--{BOUNDARY}--\r\n".encode()) + multipart(("file", png, "a"))

    response = post_raw(client, content)

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "invalid_options"


def test_one_shot_targets_array_of_numbers_is_400(client, png):
    response = one_shot(client, png, data={"targets": "[1]"})

    assert response.status_code == 400
    assert response.json()["errors"][0]["target"] == {"type": "field", "name": "targets"}


def test_one_shot_core_error_on_a_new_session_keeps_its_cookie(client, png):
    response = one_shot(client, png, data={"targets": "jpg", "options": '{"quality": 500}'})

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "invalid_options"
    assert "convertly_session=" in response.headers["set-cookie"]
    found = client.get("/api/v1/files", params={"sha256": hashlib.sha256(png).hexdigest()})
    assert len(found.json()["items"]) == 1


def test_one_shot_error_with_a_bearer_session_sets_no_cookie(client, png):
    token = client.post("/api/v1/sessions").json()["token"]
    client.cookies.clear()

    response = one_shot(
        client,
        png,
        data={"targets": "jpg", "options": '{"quality": 500}'},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 400
    assert "set-cookie" not in response.headers


def test_one_shot_bad_idempotency_key_stores_nothing(client, png, redis, storage):
    response = one_shot(client, png, headers={"Idempotency-Key": "\x7f bad"})

    assert response.status_code == 400
    assert response.json()["errors"][0]["target"] == {"type": "header", "name": "Idempotency-Key"}
    nothing_stored(redis, storage)


def test_one_shot_text_parts_are_capped_in_total(client, png, redis, storage):
    many = [("options", b"x" * 1024, None) for _ in range(70)]
    content = multipart(("targets", b"jpg", None), *many)
    content = content.removesuffix(f"--{BOUNDARY}--\r\n".encode()) + multipart(("file", png, "a"))

    response = post_raw(client, content)

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "invalid_request"
    nothing_stored(redis, storage)


@pytest.mark.parametrize(
    "content_type", ["application/vnd.api+json", "application/json; charset=utf-8"]
)
def test_json_submit_accepts_json_media_types(client, png, content_type):
    uploaded = client.post("/api/v1/files", files={"file": ("cat.png", png)}).json()
    raw = f'{{"file_id": "{uploaded["id"]}", "targets": ["jpg"]}}'.encode()

    response = client.post(URL, content=raw, headers={"Content-Type": content_type})

    assert response.status_code == 202


@pytest.mark.parametrize("headers", [{"Content-Type": "application/json"}, {}])
def test_empty_body_is_missing_field_as_before(client, headers):
    response = client.post(URL, content=b"", headers=headers)

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "missing_field"


def test_json_without_a_content_type_is_400_as_before(client, png):
    uploaded = client.post("/api/v1/files", files={"file": ("cat.png", png)}).json()
    raw = f'{{"file_id": "{uploaded["id"]}", "targets": ["jpg"]}}'.encode()

    response = client.post(URL, content=raw)

    assert response.status_code == 400
