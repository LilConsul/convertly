import asyncio
import base64
from urllib.parse import parse_qs, urlsplit

import pytest

from convertly_core.infra import keys
from convertly_core.infra.functions import call
from convertly_core.infra.records import ConversionRecord, ConversionStatus, now_ms
from convertly_core.infra.scripts import FINISH, finish_args
from convertly_core.settings import settings

LIST = "/api/v1/conversions"
NOW = now_ms()


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def owner(client, redis):
    """Start the client's session and return its owner."""
    client.get("/api/v1/session")
    [key] = [k for k in run(redis.keys("session:*")) if not k.endswith(":events")]
    return key.removeprefix("session:")


def record(owner, conv_id, created_at, **changes):
    fields = {
        "id": conv_id,
        "owner": owner,
        "source_file": "src",
        "source_format": "png",
        "target": "jpg",
        "converter": "image",
        "status": ConversionStatus.NOT_STARTED,
        "queue": "fast",
        "created_at": created_at,
        "expires_at": created_at + settings.file_ttl_seconds * 1000,
    }
    return ConversionRecord.model_validate(fields | changes)


def seed(redis, owner, conv_id, created_at, **changes):
    """Store a conversion and index it, as a submit would, at `created_at`."""
    conv = record(owner, conv_id, created_at, **changes)
    run(redis.hset(keys.conv(conv_id), mapping=conv.to_hash()))
    run(redis.zadd(keys.convs_owner(owner), {conv_id: created_at}))
    return conv


def seed_many(redis, owner, count, *, first=0):
    """`count` conversions a millisecond apart, `c{n}` created at ``NOW - 1000 + n``."""
    return [seed(redis, owner, f"c{n:03d}", NOW - 1_000 + n) for n in range(first, first + count)]


def ids(body):
    return [item["id"] for item in body["items"]]


def walk(client, href):
    """Every id the pages from `href` return, following `next`."""
    seen = []
    while href is not None:
        body = client.get(href).json()
        seen += ids(body)
        href = body["next"]
    return seen


def query(href):
    return parse_qs(urlsplit(href).query)


def test_default_page_is_20_newest_first(client, redis, owner):
    seed_many(redis, owner, 25)

    response = client.get(LIST)

    assert response.status_code == 200
    body = response.json()
    assert ids(body) == [f"c{n:03d}" for n in range(24, 4, -1)]
    assert body["limit"] == 20
    assert body["next"] is not None
    assert "start" in query(body["next"])
    assert body["first"] == f"{LIST}?limit=20"
    assert "start" not in query(body["first"])


def test_pages_concatenate_without_gaps_or_duplicates(client, redis, owner):
    seed_many(redis, owner, 25)
    seen = []
    href = f"{LIST}?limit=7"

    while href is not None:
        body = client.get(href).json()
        seen += ids(body)
        href = body["next"]
        seed_many(redis, owner, 1, first=100 + len(seen))  # newer ones arrive between pages

    assert seen == [f"c{n:03d}" for n in range(24, -1, -1)]


def test_prev_walks_back_to_the_first_page(client, redis, owner):
    seed_many(redis, owner, 25)
    seed(redis, owner, "other-target", NOW - 500, target="png")
    forward, href, last = [], f"{LIST}?limit=7&target=jpg", {}
    while href is not None:
        last = client.get(href).json()
        forward.append(ids(last))
        href = last["next"]

    backward, href = [], last["prev"]
    while href is not None:
        assert query(href)["target"] == ["jpg"]
        body = client.get(href).json()
        backward.append(ids(body))
        href = body["prev"]

    assert client.get(f"{LIST}?limit=7").json()["prev"] is None
    assert len(forward) == 4
    assert backward == forward[-2::-1]


def test_pages_split_inside_one_millisecond(client, redis, owner):
    for n in range(10):
        seed(redis, owner, f"same{n}", NOW)
    seed(redis, owner, "older", NOW - 1)

    seen = walk(client, f"{LIST}?limit=3")

    assert seen == [f"same{n}" for n in range(9, -1, -1)] + ["older"]


def test_filters_by_status_and_target(client, redis, owner):
    seed(redis, owner, "a", NOW - 6, status=ConversionStatus.FAILED, target="gif")
    seed(redis, owner, "b", NOW - 5, status=ConversionStatus.CANCELLED, target="jpg")
    seed(redis, owner, "c", NOW - 4, status=ConversionStatus.SUCCEEDED, target="jpg")
    seed(redis, owner, "d", NOW - 3, status=ConversionStatus.FAILED, target="jpg")
    seed(redis, owner, "e", NOW - 2, status=ConversionStatus.FAILED, target="webp")
    seed(redis, owner, "f", NOW - 1, status=ConversionStatus.CANCELLED, target="gif")

    href = f"{LIST}?status=failed&status=cancelled&target=jpg&target=gif&limit=2"
    body = client.get(href).json()

    assert ids(body) == ["f", "d"]
    params = query(body["next"])
    assert sorted(params["status"]) == ["cancelled", "failed"]
    assert sorted(params["target"]) == ["gif", "jpg"]
    assert params["limit"] == ["2"]
    assert query(body["first"]).keys() == {"status", "target", "limit"}
    assert ids(client.get(body["next"]).json()) == ["b", "a"]


@pytest.mark.parametrize("limit", [0, 101])
def test_limit_bounds(client, limit):
    response = client.get(f"{LIST}?limit={limit}")

    assert response.status_code == 400
    [error] = response.json()["errors"]
    assert error["code"] == "invalid_field"
    assert error["target"] == {"type": "parameter", "name": "limit"}


@pytest.mark.parametrize(
    ("param", "name"), [("status=done", "status.0"), ("target=nonsense", "target")]
)
def test_unknown_status_or_target_is_400(client, param, name):
    response = client.get(f"{LIST}?{param}")

    assert response.status_code == 400
    [error] = response.json()["errors"]
    assert error["code"] == "invalid_field"
    assert error["target"] == {"type": "parameter", "name": name}


def test_target_filter_accepts_aliases_and_any_case(client, redis, owner):
    seed(redis, owner, "a", NOW - 2, target="jpg")
    seed(redis, owner, "b", NOW - 1, target="webp")

    assert ids(client.get(f"{LIST}?target=JPEG").json()) == ["a"]


def _b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


@pytest.mark.parametrize(
    "token", ["!!!", _b64("no-colon"), _b64("soon:c1"), _b64("12:"), "é", _b64("-1:c1")]
)
def test_bad_start_token_is_400(client, token):
    response = client.get(LIST, params={"start": token})

    assert response.status_code == 400
    [error] = response.json()["errors"]
    assert error["code"] == "invalid_field"
    assert error["target"] == {"type": "parameter", "name": "start"}


def test_gone_hashes_are_skipped_and_dropped_from_the_index(client, redis, owner):
    seed_many(redis, owner, 5)
    run(redis.zadd(keys.convs_owner(owner), {"gone1": NOW - 997, "gone2": NOW - 2_000}))

    body = client.get(f"{LIST}?limit=4").json()

    assert ids(body) == ["c004", "c003", "c002", "c001"]
    assert walk(client, f"{LIST}?limit=4") == ["c004", "c003", "c002", "c001", "c000"]
    assert run(redis.zscore(keys.convs_owner(owner), "gone1")) is None
    assert run(redis.zscore(keys.convs_owner(owner), "gone2")) is None


def test_late_finished_conversion_is_still_listed(client, redis, owner, make_png):
    ttl = settings.file_ttl_seconds * 1000
    old = seed(redis, owner, "old", NOW - 2 * ttl)
    uploaded = client.post("/api/v1/files", files={"file": ("cat.png", make_png())}).json()
    new = client.post(LIST, json={"file_id": uploaded["id"], "targets": ["jpg"]}).json()

    script_keys, argv = finish_args(
        old, ConversionStatus.FAILED, worker=None, errors=[], now=now_ms()
    )
    assert run(call(redis, FINISH, script_keys, argv)) == 1

    assert ids(client.get(LIST).json()) == [new["id"], "old"]
    assert run(redis.pexpiretime(keys.convs_owner(owner))) >= run(
        redis.pexpiretime(keys.conv("old"))
    )


def test_finished_conversion_is_listed_again_after_its_index_expired(client, redis, owner):
    ttl = settings.file_ttl_seconds * 1000
    old = seed(redis, owner, "old", NOW - 2 * ttl)
    run(redis.delete(keys.convs_owner(owner)))  # it expired; no newer submit kept it

    script_keys, argv = finish_args(
        old, ConversionStatus.FAILED, worker=None, errors=[], now=now_ms()
    )
    assert run(call(redis, FINISH, script_keys, argv)) == 1

    assert ids(client.get(LIST).json()) == ["old"]


def test_no_session_gives_an_empty_page(client):
    response = client.get(LIST)

    assert response.status_code == 200
    assert response.json() == {
        "items": [],
        "limit": 20,
        "first": f"{LIST}?limit=20",
        "next": None,
        "prev": None,
    }
    assert "set-cookie" not in response.headers
