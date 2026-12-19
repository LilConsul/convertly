import asyncio
import base64
import hashlib
import pathlib
import uuid
from datetime import UTC, datetime

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from convertly_api.common.pagination import Cursor, PageStart
from convertly_api.files import repository
from convertly_api.files.schemas import FileOut
from convertly_core.infra.records import FileRecord
from integration_tests.conftest import browser_client


def upload(client, data, name="cat.png"):
    return client.post("/api/v1/files", files={"file": (name, data, "application/octet-stream")})


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def png(make_png):
    return make_png()


def test_upload_creates_a_file(client, png, storage):
    response = upload(client, png)

    assert response.status_code == 201
    body = response.json()
    sha = hashlib.sha256(png).hexdigest()
    assert body["name"] == "cat.png"
    assert body["size"] == len(png)
    assert body["format"] == "png"
    assert body["category"] == "image"
    assert body["sha256"] == sha
    assert datetime.fromisoformat(body["expires_at"]) > datetime.fromisoformat(body["created_at"])
    assert response.headers["location"] == f"/api/v1/files/{body['id']}"
    assert "convertly_session" in response.headers["set-cookie"]
    assert storage.path(sha).read_bytes() == png


def test_upload_writes_the_redis_records(client, png, redis):
    body = upload(client, png).json()
    record = run(redis.hgetall(f"file:{body['id']}"))
    owner = record["owner"]

    assert record["kind"] == "upload"
    assert run(redis.zscore(f"files:owner:{owner}", body["id"])) is not None
    assert run(redis.get(f"files:hash:{owner}:{body['sha256']}")) == body["id"]
    assert run(redis.hget(f"blob:{body['sha256']}", "refs")) == "1"
    assert run(redis.zscore("files:expiry", body["id"])) == int(record["expires_at"])


def test_same_content_in_the_same_session_returns_the_existing_file(client, png, redis):
    first = upload(client, png)
    second = upload(client, png, name="other-name.png")

    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert run(redis.hget(f"blob:{first.json()['sha256']}", "refs")) == "1"


def test_same_content_in_two_sessions_gives_two_records_and_one_blob(client, png, storage, redis):
    first = upload(client, png).json()
    other = browser_client()
    second = upload(other, png)

    assert second.status_code == 201
    assert second.json()["id"] != first["id"]
    assert run(redis.hget(f"blob:{first['sha256']}", "refs")) == "2"
    assert len(list((storage.root / "blobs").rglob("*"))) == 3  # ab/, ab/cd/, the blob


def test_file_names_are_sanitised(client, png):
    assert upload(client, png, name="../../x/evil.png").json()["name"] == "evil.png"


def test_format_comes_from_content_not_the_name(client, png):
    assert upload(client, png, name="notes.txt").json()["format"] == "png"


def test_unreadable_content_is_415(client, redis, storage):
    response = upload(client, b"\x00\x01\x02garbage", name="x.bin")

    assert response.status_code == 415
    assert response.json()["errors"][0]["code"] == "invalid_input"
    assert run(redis.keys("file:*")) == []
    assert list((storage.root / "tmp").iterdir()) == []


@pytest.fixture
def tiny_limit(request, settings, use_settings):
    request.getfixturevalue("client")  # first: it installs the default settings
    use_settings(settings.model_copy(update={"max_upload_size": 20}))


@pytest.mark.usefixtures("tiny_limit")
def test_declared_size_over_the_limit_is_413_before_reading(client):
    response = upload(client, b"x" * 200_000, name="big.txt")

    assert response.status_code == 413
    assert response.json()["errors"][0]["code"] == "input_too_large"


@pytest.mark.usefixtures("tiny_limit")
def test_size_is_enforced_while_streaming(client, png, redis, storage):
    response = upload(client, png)

    assert response.status_code == 413
    assert run(redis.keys("file:*")) == []
    assert list((storage.root / "tmp").iterdir()) == []


def test_missing_file_part_is_400(client):
    response = client.post("/api/v1/files", files={"other": ("a.png", b"x")})

    assert response.status_code == 400
    assert response.json()["errors"][0]["target"] == {"type": "field", "name": "file"}


def test_non_multipart_body_is_400(client):
    assert client.post("/api/v1/files", json={"file": "x"}).status_code == 400


def test_get_file_metadata(client, png):
    created = upload(client, png).json()

    response = client.get("/api/v1/files", params={"id": created["id"]})

    assert response.status_code == 200
    assert response.json()["items"] == [created]


def test_download_is_an_attachment_that_never_sniffs(client, png):
    created = upload(client, png).json()

    response = client.get(f"/api/v1/files/{created['id']}/content")

    assert response.status_code == 200
    assert response.content == png
    assert response.headers["content-disposition"].startswith("attachment;")
    assert 'filename="cat.png"' in response.headers["content-disposition"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-type"] == "image/png"


def test_download_of_a_file_from_a_zip_names_no_folders(client, png, redis):
    created = upload(client, png).json()
    run(redis.hset(f"file:{created['id']}", "name", "photos/2024/cat.png"))  # a zip entry's name

    response = client.get(f"/api/v1/files/{created['id']}/content")

    assert 'filename="cat.png"' in response.headers["content-disposition"]


def test_download_etag_is_the_hash(client, png):
    created = upload(client, png).json()

    response = client.get(f"/api/v1/files/{created['id']}/content")

    assert response.headers["etag"] == f'"{hashlib.sha256(png).hexdigest()}"'
    assert response.headers["cache-control"] == "private, no-cache"


@pytest.mark.parametrize(
    "template", ['"{sha}"', 'W/"{sha}"', '"x", "{sha}"', ' "x" ,  W/"{sha}" ', "*"]
)
def test_matching_if_none_match_is_304(client, png, template):
    created = upload(client, png).json()
    sha = hashlib.sha256(png).hexdigest()

    response = client.get(
        f"/api/v1/files/{created['id']}/content",
        headers={"If-None-Match": template.format(sha=sha)},
    )

    assert response.status_code == 304
    assert response.content == b""
    assert response.headers["etag"] == f'"{sha}"'
    assert response.headers["cache-control"] == "private, no-cache"


def test_other_if_none_match_is_200(client, png):
    created = upload(client, png).json()

    response = client.get(
        f"/api/v1/files/{created['id']}/content", headers={"If-None-Match": '"other"'}
    )

    assert response.status_code == 200
    assert response.content == png


def test_if_none_match_on_another_sessions_file_is_404(client, png):
    created = upload(client, png).json()
    sha = hashlib.sha256(png).hexdigest()

    response = browser_client().get(
        f"/api/v1/files/{created['id']}/content", headers={"If-None-Match": f'"{sha}"'}
    )

    assert response.status_code == 404


def test_range_still_gives_206(client, png):
    created = upload(client, png).json()

    response = client.get(f"/api/v1/files/{created['id']}/content", headers={"Range": "bytes=0-9"})

    assert response.status_code == 206
    assert response.content == png[:10]
    assert response.headers["content-range"] == f"bytes 0-9/{len(png)}"


def test_if_range_with_the_etag_gives_206(client, png):
    created = upload(client, png).json()
    sha = hashlib.sha256(png).hexdigest()

    response = client.get(
        f"/api/v1/files/{created['id']}/content",
        headers={"Range": "bytes=0-9", "If-Range": f'"{sha}"'},
    )

    assert response.status_code == 206
    assert len(response.content) == 10


def test_if_range_with_another_tag_gives_200(client, png):
    created = upload(client, png).json()

    response = client.get(
        f"/api/v1/files/{created['id']}/content",
        headers={"Range": "bytes=0-9", "If-Range": '"other"'},
    )

    assert response.status_code == 200
    assert response.content == png


@pytest.mark.parametrize(
    "url", ["/api/v1/files?id={id}", "/api/v1/files?sha256={sha}", "/api/v1/files/{id}/content"]
)
def test_other_sessions_get_404(client, png, url):
    created = upload(client, png).json()

    response = browser_client().get(url.format(id=created["id"], sha=created["sha256"]))

    assert response.status_code == 404
    assert "set-cookie" not in response.headers


def test_unknown_id_is_404(client):
    client.get("/api/v1/session")
    response = client.get("/api/v1/files", params={"id": uuid.uuid4().hex})

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "not_found"


def test_expired_file_is_404(client, png, redis):
    created = upload(client, png).json()
    run(redis.hset(f"file:{created['id']}", "expires_at", "1"))

    assert client.get("/api/v1/files", params={"id": created["id"]}).status_code == 404


def test_delete_removes_the_record_and_releases_the_blob(client, png, redis):
    created = upload(client, png).json()

    response = client.delete(f"/api/v1/files/{created['id']}")

    assert response.status_code == 204
    assert client.get("/api/v1/files", params={"id": created["id"]}).status_code == 404
    assert run(redis.hget(f"blob:{created['sha256']}", "refs")) == "0"
    assert run(redis.zscore("blobs:orphan", created["sha256"])) is not None
    assert run(redis.zscore("files:expiry", created["id"])) is None
    assert run(redis.keys("files:hash:*")) == []
    assert upload(client, png).status_code == 201


def test_delete_of_a_pinned_file_is_409(client, png, redis):
    created = upload(client, png).json()
    run(redis.sadd(f"file:{created['id']}:pins", "conv1"))

    response = client.delete(f"/api/v1/files/{created['id']}")

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "file_in_use"


def test_delete_by_another_session_is_404(client, png):
    created = upload(client, png).json()
    assert browser_client().delete(f"/api/v1/files/{created['id']}").status_code == 404


@pytest.mark.usefixtures("redis_down")
def test_upload_with_redis_down_is_503(client, png):
    response = upload(client, png)
    assert response.status_code == 503
    assert "retry-after" in response.headers


def _staged_files(storage):
    return list((storage.root / "tmp").iterdir())


def test_upload_restores_a_blob_deleted_before_its_reference(client, png, storage, monkeypatch):
    upload(browser_client(), png)  # another session stores the blob
    sha = hashlib.sha256(png).hexdigest()
    real_create = repository.create_upload

    async def scheduler_deletes_first(redis, record):
        storage.delete(record.sha256)  # the orphan sweep claimed and unlinked it meanwhile
        return await real_create(redis, record)

    monkeypatch.setattr(repository, "create_upload", scheduler_deletes_first)

    created = upload(client, png)

    assert created.status_code == 201
    assert storage.path(sha).read_bytes() == png
    assert client.get(f"/api/v1/files/{created.json()['id']}/content").content == png
    assert _staged_files(storage) == []


def test_upload_of_known_content_leaves_no_staged_file(client, png, storage):
    upload(client, png)

    assert upload(client, png).status_code == 200
    assert upload(browser_client(), png).status_code == 201
    assert _staged_files(storage) == []


def test_upload_failing_to_record_leaves_no_staged_file(client, png, storage, monkeypatch):
    upload(browser_client(), png)

    async def redis_fails(*_args):
        raise RedisConnectionError("connection reset")

    monkeypatch.setattr(repository, "create_upload", redis_fails)

    assert upload(client, png).status_code == 503
    assert _staged_files(storage) == []


def test_upload_whose_reply_is_lost_keeps_the_bytes(client, png, storage, monkeypatch):
    upload(browser_client(), png)  # another session stores the blob
    sha = hashlib.sha256(png).hexdigest()
    real_create = repository.create_upload

    async def taken_then_lost(redis, record):
        storage.delete(record.sha256)  # the orphan sweep claimed and unlinked it meanwhile
        await real_create(redis, record)  # the reference was taken...
        raise RedisConnectionError("connection reset")  # ...but the reply never came

    monkeypatch.setattr(repository, "create_upload", taken_then_lost)

    assert upload(client, png).status_code == 503
    assert storage.path(sha).read_bytes() == png
    assert _staged_files(storage) == []


def test_file_of_a_format_no_longer_known_has_no_category():
    record = FileRecord(
        id="f1",
        owner="o",
        name="old.xyz",
        size=1,
        format="no-such-format",
        sha256="0" * 64,
        created_at=0,
        expires_at=1,
        kind="upload",
    )
    assert FileOut.of(record).category is None


def digest_header(data: bytes, algorithm="sha-256") -> dict[str, str]:
    encoded = base64.b64encode(hashlib.sha256(data).digest()).decode()
    return {"Content-Digest": f"{algorithm}=:{encoded}:"}


def upload_with(client, data, headers):
    return client.post(
        "/api/v1/files",
        files={"file": ("cat.png", data, "application/octet-stream")},
        headers=headers,
    )


def test_upload_with_matching_digest_is_201(client, png):
    assert upload_with(client, png, digest_header(png)).status_code == 201


def test_upload_with_wrong_digest_is_400_and_stores_nothing(client, png, redis, storage):
    response = upload_with(client, png, digest_header(png + b"x"))

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "digest_mismatch"
    assert run(redis.keys("file:*")) == []
    assert not (storage.root / "blobs").exists() or list((storage.root / "blobs").rglob("*")) == []
    assert list((storage.root / "tmp").iterdir()) == []


def test_upload_with_malformed_digest_is_400(client, png):
    response = upload_with(client, png, {"Content-Digest": "sha-256=abc"})

    assert response.status_code == 400
    error = response.json()["errors"][0]
    assert error["code"] == "invalid_field"
    assert error["target"] == {"type": "header", "name": "Content-Digest"}


def test_upload_with_only_other_algorithms_is_201(client, png):
    headers = {"Content-Digest": "sha-512=:AAAA:"}

    assert upload_with(client, png, headers).status_code == 201


@pytest.mark.usefixtures("tiny_limit")
def test_oversized_upload_with_digest_is_413_and_leaves_nothing(client, png, redis, storage):
    response = upload_with(client, png, digest_header(png))

    assert response.status_code == 413
    assert run(redis.keys("file:*")) == []
    assert list((storage.root / "tmp").iterdir()) == []


def _ids(response):
    return [item["id"] for item in response.json()["items"]]


def test_list_files_returns_this_sessions_files_newest_first(client, make_png):
    first = upload(client, make_png((255, 0, 0))).json()
    second = upload(client, make_png((0, 255, 0))).json()

    response = client.get("/api/v1/files")

    assert response.status_code == 200
    body = response.json()
    assert _ids(response) == [second["id"], first["id"]]
    assert body["limit"] == 20
    assert body["first"] == "/api/v1/files?limit=20"
    assert body["next"] is None


def test_list_files_pages_with_next(client, make_png):
    created = [upload(client, make_png((i, 0, 0))).json()["id"] for i in range(3)]

    page = client.get("/api/v1/files", params={"limit": 2})
    rest = client.get(page.json()["next"])
    back = client.get(rest.json()["prev"])

    assert _ids(page) + _ids(rest) == created[::-1]
    assert page.json()["prev"] is None
    assert rest.json()["next"] is None
    assert _ids(back) == _ids(page)
    assert back.json()["prev"] is None


def test_list_files_without_a_session_is_empty_and_sets_no_cookie(client):
    response = client.get("/api/v1/files")

    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["next"] is None
    assert "set-cookie" not in response.headers


def test_list_files_shows_only_this_sessions_files(client, png):
    upload(browser_client(), png)
    client.get("/api/v1/session")

    assert _ids(client.get("/api/v1/files")) == []


def test_list_files_includes_result_files(client, png, redis):
    created = upload(client, png).json()
    owner = run(redis.hget(f"file:{created['id']}", "owner"))
    now = int(datetime.now(UTC).timestamp() * 1000)
    result = FileRecord(
        id=uuid.uuid4().hex,
        owner=owner,
        name="out.jpg",
        size=1,
        format="jpg",
        sha256="b" * 64,
        created_at=now + 1,
        expires_at=now + 60_000,
        kind="result",
    )
    run(redis.hset(f"file:{result.id}", mapping=result.to_hash()))
    run(redis.zadd(f"files:owner:{owner}", {result.id: result.created_at}))

    assert _ids(client.get("/api/v1/files")) == [result.id, created["id"]]


def test_list_files_filters_by_hash_in_any_case(client, make_png):
    wanted = upload(client, make_png((255, 0, 0))).json()
    upload(client, make_png((0, 0, 255)))

    for query in (wanted["sha256"], wanted["sha256"].upper()):
        response = client.get("/api/v1/files", params={"sha256": query})

        assert _ids(response) == [wanted["id"]]
        assert response.json()["first"] == f"/api/v1/files?limit=20&sha256={query}"


def test_list_files_hash_of_another_sessions_file_is_404(client, png):
    sha = upload(browser_client(), png).json()["sha256"]
    client.get("/api/v1/session")

    assert client.get("/api/v1/files", params={"sha256": sha}).status_code == 404


def test_list_files_id_and_hash_filters_combine(client, make_png):
    first = upload(client, make_png((255, 0, 0))).json()
    second = upload(client, make_png((0, 255, 0))).json()

    both = client.get("/api/v1/files", params={"id": [first["id"], second["id"]]})
    mismatch = client.get("/api/v1/files", params={"id": first["id"], "sha256": second["sha256"]})

    assert _ids(both) == [second["id"], first["id"]]
    assert mismatch.status_code == 404


def test_list_files_by_id_reads_the_files_without_walking_the_index(client, make_png, monkeypatch):
    first = upload(client, make_png((255, 0, 0))).json()
    upload(client, make_png((0, 255, 0)))

    async def no_walk(*_args, **_kwargs):
        raise AssertionError("walked the index")

    monkeypatch.setattr("convertly_api.files.service.walk_index", no_walk)
    response = client.get("/api/v1/files", params={"id": first["id"]})

    assert _ids(response) == [first["id"]]


def test_list_files_by_id_pages_like_the_list(client, make_png):
    ids = [upload(client, make_png((n, 0, 0))).json()["id"] for n in range(3)]

    listed = _ids(client.get("/api/v1/files"))
    p1 = client.get("/api/v1/files", params={"id": ids, "limit": 2}).json()
    p2 = client.get(p1["next"]).json()
    back = client.get(p2["prev"]).json()

    assert sorted(listed) == sorted(ids)
    assert [f["id"] for f in p1["items"]] == listed[:2]
    assert [f["id"] for f in p2["items"]] == listed[2:]
    assert p2["next"] is None
    assert [f["id"] for f in back["items"]] == listed[:2]


@pytest.mark.parametrize("param", ["id", "sha256"])
def test_list_files_picking_a_missing_file_is_404_on_any_page(client, png, param):
    upload(client, png)
    value = "nope" if param == "id" else "a" * 64
    start = PageStart(Cursor(score=1, id="x")).encode()

    response = client.get("/api/v1/files", params={param: value, "start": start})

    assert response.status_code == 404


def test_list_files_without_a_session_picking_a_file_is_404(client):
    response = client.get("/api/v1/files", params={"sha256": "a" * 64})

    assert response.status_code == 404
    assert "set-cookie" not in response.headers


@pytest.mark.parametrize("value", ["abc", "g" * 64])
def test_list_files_refuses_a_malformed_hash(client, value):
    response = client.get("/api/v1/files", params={"sha256": value})

    assert response.status_code == 400
    error = response.json()["errors"][0]
    assert error["code"] == "invalid_field"
    assert error["target"] == {"type": "parameter", "name": "sha256"}


def test_list_files_hides_an_expired_file_without_dropping_it(client, png, redis):
    created = upload(client, png).json()
    owner = run(redis.hget(f"file:{created['id']}", "owner"))
    run(redis.hset(f"file:{created['id']}", "expires_at", "1"))

    assert _ids(client.get("/api/v1/files")) == []
    # The scheduler's sweep still finds it to release the blob.
    assert run(redis.zscore(f"files:owner:{owner}", created["id"])) is not None


def test_list_files_drops_index_entries_whose_file_is_gone(client, png, redis):
    created = upload(client, png).json()
    owner = run(redis.hget(f"file:{created['id']}", "owner"))
    run(redis.delete(f"file:{created['id']}"))

    assert _ids(client.get("/api/v1/files")) == []
    assert run(redis.zscore(f"files:owner:{owner}", created["id"])) is None


def test_list_files_bad_start_token_is_400(client):
    response = client.get("/api/v1/files", params={"start": "!!"})

    assert response.status_code == 400
    assert response.json()["errors"][0]["target"] == {"type": "parameter", "name": "start"}


def _no_space(*_args, **_kwargs):
    raise OSError(28, "No space left on device")


def _assert_storage_unavailable(response):
    assert response.status_code == 503
    assert response.json()["errors"][0]["code"] == "storage_unavailable"
    assert response.headers["retry-after"] == "5"
    assert "space" not in response.text.lower()
    assert "errno" not in response.text.lower()


def test_upload_when_staging_fails_is_503(client, png, storage, monkeypatch):
    monkeypatch.setattr("anyio.open_file", _no_space)

    _assert_storage_unavailable(upload(client, png))
    assert list((storage.root / "tmp").iterdir()) == []


def test_upload_when_saving_fails_is_503_and_leaves_nothing_staged(
    client, png, redis, storage, monkeypatch
):
    monkeypatch.setattr(type(storage), "save_file", _no_space)

    _assert_storage_unavailable(upload(client, png))
    assert run(redis.keys("file:*")) == []
    assert list((storage.root / "tmp").iterdir()) == []


def _stat_fails_for(sha, monkeypatch):
    original = pathlib.Path.stat

    def stat(self, *args, **kwargs):
        if self.name == sha:
            raise OSError(5, "Input/output error")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "stat", stat)


def test_download_when_storage_fails_is_503(client, png, monkeypatch):
    created = upload(client, png).json()
    _stat_fails_for(created["sha256"], monkeypatch)

    _assert_storage_unavailable(client.get(f"/api/v1/files/{created['id']}/content"))


def test_upload_when_renaming_fails_is_503_and_leaves_nothing_staged(
    client, png, storage, monkeypatch
):
    monkeypatch.setattr("anyio.Path.rename", _no_space)

    _assert_storage_unavailable(upload(client, png))
    assert list((storage.root / "tmp").iterdir()) == []


def test_upload_when_finish_save_fails_is_503(client, png, storage, monkeypatch):
    monkeypatch.setattr(type(storage), "finish_save", _no_space)

    _assert_storage_unavailable(upload(client, png))


def test_failing_finish_save_does_not_hide_the_original_error(client, png, storage, monkeypatch):
    async def down(*_args, **_kwargs):
        raise RedisConnectionError

    monkeypatch.setattr(repository, "create_upload", down)
    monkeypatch.setattr(type(storage), "finish_save", _no_space)

    response = upload(client, png)

    assert response.status_code == 503
    assert response.json()["errors"][0]["code"] == "service_unavailable"


def test_missing_blob_is_still_404(client, png, storage):
    created = upload(client, png).json()
    storage.path(created["sha256"]).unlink()

    response = client.get(f"/api/v1/files/{created['id']}/content")

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "not_found"
