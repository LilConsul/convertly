"""The per-session limit on active (queued or running) conversions."""

import asyncio

import pytest

from convertly_core.infra import keys
from convertly_core.infra.records import (
    ConversionRecord,
    ConversionStatus,
    FileRecord,
    StoredError,
    now_ms,
)
from convertly_core.infra.scripts import (
    FINISH,
    REQUEUE,
    START,
    SUCCEED,
    finish_args,
    requeue_args,
    start_args,
    succeed_args,
)
from convertly_core.settings import Settings

LIMIT = 2


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        storage_dir=tmp_path / "storage",
        cookie_secure=False,
        rate_limits_enabled=False,
        min_free_space=0,  # never depend on the runner's free disk
        max_active_conversions=LIMIT,
    )


@pytest.fixture
def uploaded(client, make_png):
    return client.post("/api/v1/files", files={"file": ("cat.png", make_png())}).json()


@pytest.fixture
def owner(redis, uploaded):
    return run(redis.hget(keys.file(uploaded["id"]), "owner"))


def convert(client, file_id, quality=80, **kwargs):
    body = {"file_id": file_id, "targets": ["jpg"], "options": {"quality": quality}}
    return client.post("/api/v1/conversions", json=body, **kwargs)


def fill(client, uploaded, count=LIMIT):
    """Submit `count` conversions that stay queued; return their ids."""
    ids = []
    for quality in range(50, 50 + count):
        response = convert(client, uploaded["id"], quality=quality)
        assert response.status_code == 202
        ids.append(response.json()["id"])
    return ids


def conversion_ids(redis):
    return {k.removeprefix("conv:") for k in run(redis.keys("conv:*")) if not k.endswith(":events")}


def load(redis, conv_id):
    return ConversionRecord.from_hash(conv_id, run(redis.hgetall(keys.conv(conv_id))))


def start(redis, conv_id):
    conv = load(redis, conv_id)
    script_keys, argv = start_args(conv, attempt=conv.attempts + 1, worker="w1", now=now_ms())
    assert run(redis.eval(START, len(script_keys), *script_keys, *argv)) == 1
    return load(redis, conv_id)


def succeed(redis, conv_id):
    conv = start(redis, conv_id)
    now = now_ms()
    result = FileRecord(
        id=f"r-{conv_id}",
        owner=conv.owner,
        name="cat.jpg",
        size=3,
        format="jpg",
        sha256="c" * 64,
        created_at=now,
        expires_at=conv.expires_at,
        kind="result",
    )
    script_keys, argv = succeed_args(conv, result, worker="w1", now=now, report=None)
    assert run(redis.eval(SUCCEED, len(script_keys), *script_keys, *argv)) == 1


def fail(redis, conv_id):
    conv = start(redis, conv_id)
    error = StoredError(code="conversion_failed", message="Boom.")
    script_keys, argv = finish_args(
        conv, ConversionStatus.FAILED, worker="w1", errors=[error], now=now_ms()
    )
    assert run(redis.eval(FINISH, len(script_keys), *script_keys, *argv)) == 1


def assert_limited(response):
    assert response.status_code == 429
    assert response.json()["errors"][0]["code"] == "active_conversions_limit"
    assert response.headers["retry-after"] == "5"


def test_third_active_submit_is_429(client, uploaded, redis, owner):
    created = fill(client, uploaded)

    response = convert(client, uploaded["id"], quality=90)

    assert_limited(response)
    assert conversion_ids(redis) == set(created)
    assert run(redis.smembers(keys.convs_active(owner))) == set(created)
    assert run(redis.lrange(keys.pending("fast", owner), 0, -1)) == created
    assert run(redis.smembers(keys.file_pins(uploaded["id"]))) == set(created)


def test_active_set_lives_for_the_session_ttl(client, uploaded, redis, owner, settings):
    fill(client, uploaded, count=1)

    ttl = run(redis.pttl(keys.convs_active(owner)))

    assert settings.session_ttl_seconds * 1000 - 5_000 < ttl <= settings.session_ttl_seconds * 1000


@pytest.mark.parametrize("finish", ["succeed", "fail", "cancel"])
def test_finishing_frees_a_slot(client, uploaded, redis, owner, finish):
    first, _second = fill(client, uploaded)
    match finish:
        case "succeed":
            succeed(redis, first)
        case "fail":
            fail(redis, first)
        case "cancel":
            assert client.delete(f"/api/v1/conversions/{first}").status_code == 200

    assert first not in run(redis.smembers(keys.convs_active(owner)))
    assert convert(client, uploaded["id"], quality=90).status_code == 202


def test_cancelling_a_running_conversion_keeps_its_slot(client, uploaded, redis):
    first, _second = fill(client, uploaded)
    start(redis, first)

    assert client.delete(f"/api/v1/conversions/{first}").status_code == 202

    assert_limited(convert(client, uploaded["id"], quality=90))


def test_requeue_keeps_slot(client, uploaded, redis, owner):
    first, _second = fill(client, uploaded)
    conv = start(redis, first)
    script_keys, argv = requeue_args(conv, worker="w1")
    assert run(redis.eval(REQUEUE, len(script_keys), *script_keys, *argv)) == 1

    assert first in run(redis.smembers(keys.convs_active(owner)))
    assert_limited(convert(client, uploaded["id"], quality=90))


def test_stale_member_pruned(client, uploaded, redis, owner):
    run(redis.hset(keys.conv("done"), mapping={"status": "succeeded", "owner": owner}))
    run(redis.sadd(keys.convs_active(owner), "gone", "done"))

    response = convert(client, uploaded["id"])

    assert response.status_code == 202
    assert run(redis.smembers(keys.convs_active(owner))) == {response.json()["id"]}


def test_active_count_ignores_finished_and_missing_members(client, uploaded, redis, owner):
    first, second = fill(client, uploaded)
    run(redis.sadd(keys.convs_active(owner), "gone"))
    assert client.get("/api/v1/session").json()["active_conversions"] == 2
    start(redis, second)
    assert client.get("/api/v1/session").json()["active_conversions"] == 2

    run(redis.hset(keys.conv(first), "status", "succeeded"))

    assert client.get("/api/v1/session").json()["active_conversions"] == 1
    assert run(redis.scard(keys.convs_active(owner))) == 3  # read-only: nothing pruned


def test_reuse_hit_and_idempotent_replay_pass_at_limit(client, uploaded, redis):
    earlier = convert(client, uploaded["id"], quality=80).json()
    succeed(redis, earlier["id"])
    keyed = convert(client, uploaded["id"], quality=70, headers={"Idempotency-Key": "k-1"})
    assert keyed.status_code == 202
    fill(client, uploaded, count=1)
    assert_limited(convert(client, uploaded["id"], quality=90))
    before = conversion_ids(redis)

    reused = convert(client, uploaded["id"], quality=80)
    replayed = convert(client, uploaded["id"], quality=70, headers={"Idempotency-Key": "k-1"})

    assert (reused.status_code, reused.json()["id"]) == (202, earlier["id"])
    assert (replayed.status_code, replayed.json()["id"]) == (202, keyed.json()["id"])
    assert conversion_ids(redis) == before


def test_a_refused_submit_frees_its_idempotency_key(client, uploaded, redis, owner):
    fill(client, uploaded)
    assert_limited(convert(client, uploaded["id"], quality=90, headers={"Idempotency-Key": "k"}))

    assert run(redis.exists(keys.idem(owner, "k"))) == 0
