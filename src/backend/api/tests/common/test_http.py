import json
import re

import pytest
from pydantic import BaseModel
from starlette.requests import Request

from convertly_api.common.http import revalidated

PATHS = ["/api/v1/formats", "/api/v1/limits", "/api/v1/converters", "/api/v1/converters/image"]


class Sample(BaseModel):
    name: str
    count: int


def request(if_none_match: str | None = None) -> Request:
    headers = [(b"if-none-match", if_none_match.encode())] if if_none_match is not None else []
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers})


def test_revalidated_sets_etag_and_no_cache():
    model = Sample(name="a", count=2)
    response = revalidated(request(), model)
    assert response.status_code == 200
    assert re.fullmatch(r'"[0-9a-f]{32}"', response.headers["ETag"])
    assert response.headers["Cache-Control"] == "no-cache"
    assert json.loads(bytes(response.body)) == model.model_dump(mode="json")


def test_revalidated_etag_follows_the_content():
    one = revalidated(request(), Sample(name="a", count=1)).headers["ETag"]
    same = revalidated(request(), Sample(name="a", count=1)).headers["ETag"]
    other = revalidated(request(), Sample(name="a", count=2)).headers["ETag"]
    assert one == same != other


@pytest.mark.parametrize("path", PATHS)
def test_discovery_reads_answer_304_on_a_matching_etag(client, path):
    first = client.get(path)
    assert first.status_code == 200
    etag = first.headers["ETag"]
    for value in (etag, f"W/{etag}", f'"other", {etag}'):
        again = client.get(path, headers={"If-None-Match": value})
        assert again.status_code == 304
        assert again.content == b""
        assert again.headers["ETag"] == etag
        assert again.headers["Cache-Control"] == "no-cache"
    assert client.get(path, headers={"If-None-Match": '"other"'}).status_code == 200


def test_formats_etag_changes_when_a_worker_starts(client, add_worker):
    before = client.get("/api/v1/formats").headers["ETag"]
    add_worker("w1", "fast", ["image"])
    assert client.get("/api/v1/formats").headers["ETag"] != before


def test_ready_has_no_etag(client, add_worker):
    add_worker("w1", "fast", ["image"])
    add_worker("w2", "slow", ["image"])
    assert "ETag" not in client.get("/api/v1/ready").headers
