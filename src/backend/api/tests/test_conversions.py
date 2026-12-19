import asyncio
import uuid
from datetime import datetime

import fakeredis
import pytest
from redis import exceptions as redis_errors

from convertly_api.conversions import service
from integration_tests.conftest import browser_client


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def uploaded(client, make_png):
    return client.post("/api/v1/files", files={"file": ("cat.png", make_png())}).json()


def convert(client, file_id, targets=("jpg",), options=None, **kwargs):
    body = {"file_id": file_id, "targets": list(targets), "options": options or {}}
    return client.post("/api/v1/conversions", json=body, **kwargs)


def test_create_answers_202_with_the_conversion(client, uploaded, redis):
    response = convert(
        client, uploaded["id"], options={"quality": 80}, headers={"X-Request-ID": "req-42"}
    )

    assert response.status_code == 202
    body = response.json()
    assert response.headers["location"] == f"/api/v1/conversions/{body['id']}"
    assert body["href"] == response.headers["location"]
    assert int(response.headers["retry-after"]) >= 1
    assert body["status"] == "not_started"
    assert body["attempts"] == 0
    assert body["source"] == {"file_id": uploaded["id"], "format": "png"}
    assert body["target"] == "jpg"
    assert body["converter"] == "image"
    assert body["options"] == {"quality": 80}
    assert body["queue"] == {"name": "fast", "position": None, "estimated_start": None}
    assert body["result"] is None
    assert body["errors"] == []
    assert datetime.fromisoformat(body["expires_at"]) > datetime.fromisoformat(body["created_at"])
    assert run(redis.hget(f"conv:{body['id']}", "request_id")) == "req-42"


def test_a_waiting_conversion_shows_the_scheduler_s_estimate(client, uploaded, redis):
    conv = convert(client, uploaded["id"]).json()
    run(
        redis.hset(
            f"conv:{conv['id']}",
            mapping={"queue_position": 2, "estimated_start": 1_800_000_000_000},
        )
    )

    queue = client.get(conv["href"]).json()["queue"]

    assert queue["position"] == 2
    assert datetime.fromisoformat(queue["estimated_start"]).timestamp() == 1_800_000_000


def test_create_pins_the_source_and_indexes_the_conversion(client, uploaded, redis):
    conv = convert(client, uploaded["id"]).json()

    assert run(redis.smembers(f"file:{uploaded['id']}:pins")) == {conv["id"]}
    owner = run(redis.hget(f"file:{uploaded['id']}", "owner"))
    assert run(redis.zscore(f"convs:owner:{owner}", conv["id"])) is not None
    assert run(redis.hget(f"conv:{conv['id']}", "status")) == "not_started"


@pytest.mark.parametrize("key", ["strip-metadata", "strip_metadata"])
def test_public_options_keep_submitted_spelling_and_values(client, uploaded, key):
    options = {key: False, "quality": "80"}
    response = convert(client, uploaded["id"], options=options)

    assert response.status_code == 202
    assert response.json()["options"] == options
    assert client.get(response.headers["location"]).json()["options"] == options


def test_target_aliases_are_canonical(client, uploaded):
    assert convert(client, uploaded["id"], targets=["JPEG"]).json()["target"] == "jpg"


def _nothing_created(redis):
    assert run(redis.keys("pending:*")) == []
    assert run(redis.keys("conv:*")) == []


def test_invalid_option_is_400_and_queues_nothing(client, uploaded, redis):
    response = convert(client, uploaded["id"], options={"quality": 500})

    assert response.status_code == 400
    error = response.json()["errors"][0]
    assert error["code"] == "invalid_options"
    assert error["target"] == {"type": "field", "name": "options.quality"}
    _nothing_created(redis)


@pytest.mark.parametrize("target", ["mp3", "nope"])
def test_unsupported_target_is_400(client, uploaded, redis, target):
    response = convert(client, uploaded["id"], targets=[target])

    assert response.status_code == 400
    error = response.json()["errors"][0]
    assert error["code"] == "unsupported"
    assert error["target"] == {"type": "field", "name": "targets.0"}
    _nothing_created(redis)


def test_unsupported_target_lists_what_the_source_converts_to(client, uploaded):
    message = convert(client, uploaded["id"], targets=["mp3"]).json()["errors"][0]["message"]

    assert message.startswith("No conversion from png to mp3.")
    assert "png converts to:" in message
    assert "jpg" in message


def test_unknown_target_suggests_close_names(client, uploaded):
    message = convert(client, uploaded["id"], targets=["jgp"]).json()["errors"][0]["message"]

    assert "Did you mean: jpg, jp2?" in message


def test_several_targets_make_a_batch_with_one_item_per_target(client, uploaded):
    response = convert(client, uploaded["id"], targets=["jpg", "gif"], options={"quality": 80})

    assert response.status_code == 202
    body = response.json()
    assert response.headers["location"] == f"/api/v1/batches/{body['id']}"
    assert body["href"] == response.headers["location"]
    assert int(response.headers["retry-after"]) >= 1
    assert body["counts"]["total"] == 2
    assert sorted(item["target"] for item in body["items"]["items"]) == ["gif", "jpg"]
    assert client.get(response.headers["location"]).json()["counts"]["total"] == 2


def test_several_targets_retried_with_the_same_key_return_the_same_batch(client, uploaded):
    first = convert(
        client, uploaded["id"], targets=["jpg", "gif"], headers={"Idempotency-Key": "k"}
    )
    again = convert(
        client, uploaded["id"], targets=["jpg", "gif"], headers={"Idempotency-Key": "k"}
    )

    assert again.status_code == 202
    assert again.json()["id"] == first.json()["id"]


def test_several_targets_of_a_missing_file_is_404(client):
    response = convert(client, "0" * 32, targets=["jpg", "gif"])

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "not_found"


def test_several_targets_with_a_bad_option_is_400(client, uploaded):
    response = convert(client, uploaded["id"], targets=["jpg", "gif"], options={"nope": 1})

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "invalid_options"


def test_no_targets_is_400(client, uploaded):
    response = convert(client, uploaded["id"], targets=[])
    assert response.status_code == 400
    assert response.json()["errors"][0]["target"]["name"] == "targets"


def test_missing_file_id_is_400(client):
    response = client.post("/api/v1/conversions", json={"targets": ["jpg"]})
    assert response.status_code == 400
    assert response.json()["errors"][0] == {
        "code": "missing_field",
        "message": response.json()["errors"][0]["message"],
        "more_info": response.json()["errors"][0]["more_info"],
        "target": {"type": "field", "name": "file_id"},
    }


def test_another_sessions_file_is_404(uploaded, redis):
    response = convert(browser_client(), uploaded["id"])

    assert response.status_code == 404
    _nothing_created(redis)


def test_expired_file_is_404(client, uploaded, redis):
    run(redis.hset(f"file:{uploaded['id']}", "expires_at", "1"))

    assert convert(client, uploaded["id"]).status_code == 404
    _nothing_created(redis)


def test_get_conversion(client, uploaded):
    created = convert(client, uploaded["id"]).json()

    response = client.get(f"/api/v1/conversions/{created['id']}")

    assert response.status_code == 200
    assert response.json() == created


def test_conversion_trace_is_the_submit_request_id(client, uploaded):
    created = convert(client, uploaded["id"], headers={"X-Request-ID": "abc-123"}).json()

    response = client.get(f"/api/v1/conversions/{created['id']}")

    assert response.json()["trace"] == "abc-123"


def test_get_conversion_of_another_session_is_404(client, uploaded):
    created = convert(client, uploaded["id"]).json()
    assert browser_client().get(f"/api/v1/conversions/{created['id']}").status_code == 404


def test_get_unknown_conversion_is_404(client):
    client.get("/api/v1/session")
    assert client.get(f"/api/v1/conversions/{uuid.uuid4().hex}").status_code == 404


def test_succeeded_conversion_links_its_result(client, uploaded, redis):
    created = convert(client, uploaded["id"]).json()
    run(
        redis.hset(
            f"conv:{created['id']}",
            mapping={
                "status": "succeeded",
                "result_file": "r1",
                "stage": "packaging",
                "percent": 100,
            },
        )
    )

    body = client.get(f"/api/v1/conversions/{created['id']}").json()

    assert body["status"] == "succeeded"
    assert body["result"] == {"file_id": "r1", "href": "/api/v1/files/r1"}
    assert body["progress"] == {"stage": "succeeded", "step": None, "percent": 100}


def test_failed_conversion_carries_errors_in_the_error_model(client, uploaded, redis):
    created = convert(client, uploaded["id"]).json()
    run(
        redis.hset(
            f"conv:{created['id']}",
            mapping={
                "status": "failed",
                "errors": '[{"code": "invalid_input", "message": "Not an image."}]',
            },
        )
    )

    [error] = client.get(f"/api/v1/conversions/{created['id']}").json()["errors"]

    assert error["code"] == "invalid_input"
    assert error["message"] == "Not an image."
    assert error["more_info"]


def test_list_conversions_newest_first(client, uploaded):
    first = convert(client, uploaded["id"]).json()
    second = convert(client, uploaded["id"], targets=["gif"]).json()

    response = client.get("/api/v1/conversions")

    assert response.status_code == 200
    assert [c["id"] for c in response.json()["items"]] == [second["id"], first["id"]]


def test_list_without_a_session_is_empty_and_sets_no_cookie(client):
    response = client.get("/api/v1/conversions")

    assert response.json()["items"] == []
    assert response.json()["next"] is None
    assert "set-cookie" not in response.headers


def test_list_shows_only_this_sessions_conversions(client, uploaded):
    convert(client, uploaded["id"])
    other = browser_client()
    other.get("/api/v1/session")

    assert other.get("/api/v1/conversions").json()["items"] == []


@pytest.mark.usefixtures("redis_down")
def test_create_with_redis_down_is_503(client):
    response = convert(client, "x")
    assert response.status_code == 503
    assert "retry-after" in response.headers


def _owner(redis, file_id):
    return run(redis.hget(f"file:{file_id}", "owner"))


def test_submit_appends_to_the_session_pending_list(client, uploaded, redis):
    first = convert(client, uploaded["id"]).json()
    second = convert(client, uploaded["id"]).json()

    owner = _owner(redis, uploaded["id"])
    assert run(redis.lrange(f"pending:fast:{owner}", 0, -1)) == [first["id"], second["id"]]


def test_a_session_is_in_the_rotation_once(client, uploaded, redis):
    convert(client, uploaded["id"])
    convert(client, uploaded["id"])

    owner = _owner(redis, uploaded["id"])
    assert run(redis.lrange("pending:fast:sessions", 0, -1)) == [owner]


def test_submit_queues_nothing_in_the_broker(client, uploaded, redis):
    convert(client, uploaded["id"])

    assert run(redis.exists("queue:fast")) == 0


def test_submit_sets_the_owner_index_expiry_and_keeps_old_entries(client, uploaded, redis):
    owner = _owner(redis, uploaded["id"])
    run(redis.zadd(f"convs:owner:{owner}", {"old": 1}))

    conv = convert(client, uploaded["id"]).json()

    assert run(redis.zscore(f"convs:owner:{owner}", "old")) == 1
    expires_at = int(run(redis.hget(f"conv:{conv['id']}", "expires_at")))
    assert run(redis.pexpiretime(f"convs:owner:{owner}")) == expires_at


def test_redis_failure_on_submit_leaves_nothing_pinned(client, uploaded, redis, monkeypatch):
    async def fail(*_args, **_kwargs):
        raise redis_errors.ConnectionError("down")

    monkeypatch.setattr(fakeredis.FakeAsyncRedis, "fcall", fail)

    assert convert(client, uploaded["id"]).status_code == 503

    assert run(redis.smembers(f"file:{uploaded['id']}:pins")) == set()
    assert run(redis.keys("conv:*")) == []
    assert run(redis.keys("pending:*")) == []


def test_delete_cancels_a_queued_conversion(client, uploaded, redis):
    conv = convert(client, uploaded["id"]).json()

    response = client.delete(f"/api/v1/conversions/{conv['id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == conv["id"]
    assert body["status"] == "cancelled"
    assert body["cancel_requested"] is False
    assert body["finished_at"] is not None
    owner = _owner(redis, uploaded["id"])
    assert run(redis.lrange(f"pending:fast:{owner}", 0, -1)) == []
    assert run(redis.smembers(f"file:{uploaded['id']}:pins")) == set()


def test_delete_asks_a_running_conversion_to_stop(client, uploaded, redis):
    conv = convert(client, uploaded["id"]).json()
    run(redis.hset(f"conv:{conv['id']}", mapping={"status": "in_progress", "worker": "w1"}))

    response = client.delete(f"/api/v1/conversions/{conv['id']}")

    assert response.status_code == 202
    body = response.json()
    assert (body["status"], body["cancel_requested"]) == ("in_progress", True)
    assert run(redis.hget(f"conv:{conv['id']}", "cancel")) == "1"
    assert run(redis.smembers(f"file:{uploaded['id']}:pins")) == {conv["id"]}


def test_a_new_conversion_has_no_cancel_request(client, uploaded):
    assert convert(client, uploaded["id"]).json()["cancel_requested"] is False


def test_delete_is_idempotent(client, uploaded):
    conv = convert(client, uploaded["id"]).json()
    first = client.delete(f"/api/v1/conversions/{conv['id']}")

    second = client.delete(f"/api/v1/conversions/{conv['id']}")

    assert second.status_code == 200
    assert second.json() == first.json()


def test_delete_leaves_a_finished_conversion_and_its_result(client, uploaded, redis):
    conv = convert(client, uploaded["id"]).json()
    run(redis.hset(f"conv:{conv['id']}", mapping={"status": "succeeded", "result_file": "r1"}))

    response = client.delete(f"/api/v1/conversions/{conv['id']}")

    assert response.status_code == 200
    assert response.json()["status"] == "succeeded"
    assert response.json()["result"]["file_id"] == "r1"
    assert run(redis.hget(f"conv:{conv['id']}", "cancel")) == "0"


def test_delete_of_another_session_is_404(client, uploaded, redis):
    conv = convert(client, uploaded["id"]).json()

    assert browser_client().delete(f"/api/v1/conversions/{conv['id']}").status_code == 404
    assert run(redis.hget(f"conv:{conv['id']}", "status")) == "not_started"


def test_delete_of_an_unknown_conversion_is_404(client):
    client.get("/api/v1/session")
    assert client.delete(f"/api/v1/conversions/{uuid.uuid4().hex}").status_code == 404


def _idem(key="k-1"):
    return {"Idempotency-Key": key}


def _conversion_count(redis):
    return len([k for k in run(redis.keys("conv:*")) if not k.endswith(":events")])


def _idem_owner(redis, uploaded):
    return run(redis.hget(f"file:{uploaded['id']}", "owner"))


def test_same_key_returns_the_same_conversion(client, uploaded, redis):
    first = convert(client, uploaded["id"], headers=_idem())
    second = convert(client, uploaded["id"], headers=_idem())

    assert first.status_code == second.status_code == 202
    assert second.json()["id"] == first.json()["id"]
    assert second.headers["location"] == first.headers["location"]
    assert _conversion_count(redis) == 1
    assert run(redis.llen(f"pending:fast:{_idem_owner(redis, uploaded)}")) == 1


def test_retry_after_source_expires_returns_404(client, uploaded, redis):
    file_id = uploaded["id"]
    first = convert(client, file_id, options={"quality": 50}, headers=_idem())
    run(redis.delete(f"file:{file_id}"))

    retry = convert(client, file_id, options={"quality": 50}, headers=_idem())

    assert first.status_code == 202
    assert retry.status_code == 404


def test_same_key_other_body_is_409_reused(client, uploaded, redis):
    convert(client, uploaded["id"], headers=_idem())
    response = convert(client, uploaded["id"], options={"quality": 50}, headers=_idem())

    assert response.status_code == 409
    error = response.json()["errors"][0]
    assert error["code"] == "idempotency_key_reused"
    assert error["target"] == {"type": "header", "name": "Idempotency-Key"}
    assert _conversion_count(redis) == 1


def test_same_key_while_running_is_409_in_progress(client, uploaded, redis):
    owner = _idem_owner(redis, uploaded)
    body = {"file_id": uploaded["id"], "targets": ["jpg"], "options": {}}
    run(
        redis.hset(
            f"idem:{owner}:conversion:k-1",
            mapping={"state": "processing", "body_hash": _hash(body)},
        )
    )

    response = convert(client, uploaded["id"], headers=_idem())

    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "request_in_progress"
    _nothing_created(redis)


def _hash(body):
    import hashlib
    import json

    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def test_failed_submit_frees_the_key(client, uploaded, redis):
    bad = convert(client, uploaded["id"], options={"quality": 1000}, headers=_idem())
    assert bad.status_code == 400
    assert run(redis.keys("idem:*")) == []

    assert convert(client, uploaded["id"], headers=_idem()).status_code == 202


def test_keys_are_per_session(client, uploaded, make_png, redis):
    first = convert(client, uploaded["id"], headers=_idem())
    other = browser_client()
    other_file = other.post("/api/v1/files", files={"file": ("cat.png", make_png())}).json()
    second = convert(other, other_file["id"], headers=_idem())

    assert second.status_code == 202
    assert second.json()["id"] != first.json()["id"]
    assert _conversion_count(redis) == 2


@pytest.mark.parametrize("key", ["", "a" * 256, "café".encode(), "tab\tkey"])
def test_bad_key_is_400(client, uploaded, redis, key):
    response = convert(client, uploaded["id"], headers=_idem(key))

    assert response.status_code == 400
    error = response.json()["errors"][0]
    assert error["code"] == "invalid_field"
    assert error["target"] == {"type": "header", "name": "Idempotency-Key"}
    _nothing_created(redis)


def test_replay_of_an_expired_conversion_runs_again(client, uploaded, redis):
    first = convert(client, uploaded["id"], headers=_idem()).json()
    run(redis.delete(f"conv:{first['id']}"))

    second = convert(client, uploaded["id"], headers=_idem())

    assert second.status_code == 202
    assert second.json()["id"] != first["id"]


def test_key_lives_for_the_idempotency_ttl(client, uploaded, redis):
    convert(client, uploaded["id"], headers=_idem())
    owner = _idem_owner(redis, uploaded)

    assert 60_000 < run(redis.pttl(f"idem:{owner}:conversion:k-1")) <= 86_400_000


def test_a_key_being_processed_expires_within_a_minute(client, uploaded, monkeypatch):
    # A request killed between claim and complete must not block retries for a whole day.
    real_create = service._create
    seen = []

    async def create(client_redis, source, item, *, owner):
        seen.append(await client_redis.pttl(f"idem:{owner}:conversion:k-1"))
        return await real_create(client_redis, source, item, owner=owner)

    monkeypatch.setattr(service, "_create", create)

    assert convert(client, uploaded["id"], headers=_idem()).status_code == 202
    assert 0 < seen[0] <= 60_000


def _succeed(redis, conv_id, *, result_id="r1", result_expires_at=None, report=None):
    """Finish a conversion the way the worker does: its START then SUCCEED functions."""
    from convertly_core.infra import keys
    from convertly_core.infra.functions.conversions import START, SUCCEED
    from convertly_core.infra.records import ConversionRecord, FileRecord, now_ms

    now = now_ms()
    fields = run(redis.hgetall(keys.conv(conv_id)))
    conv = ConversionRecord.from_hash(conv_id, fields)
    run(START(redis, conv, attempt=1, worker="w1", now=now))
    result = FileRecord(
        id=result_id,
        owner=conv.owner,
        name="cat.jpg",
        size=3,
        format="jpg",
        sha256="c" * 64,
        created_at=now,
        expires_at=result_expires_at or conv.expires_at,
        kind="result",
    )
    assert run(SUCCEED(redis, conv, result, worker="w1", now=now, report=report)) == 1


def test_repeat_request_returns_the_earlier_result(client, uploaded, redis):
    first = convert(client, uploaded["id"], options={"quality": 80}).json()
    _succeed(redis, first["id"])
    owner = _idem_owner(redis, uploaded)
    pending_before = run(redis.lrange(f"pending:fast:{owner}", 0, -1))

    again = convert(client, uploaded["id"], options={"quality": 80})

    assert again.status_code == 202
    assert again.json()["id"] == first["id"]
    assert again.json()["status"] == "succeeded"
    assert again.headers["location"] == f"/api/v1/conversions/{first['id']}"
    assert _conversion_count(redis) == 1
    assert run(redis.lrange(f"pending:fast:{owner}", 0, -1)) == pending_before


REPORT = {
    "kind": "webp",
    "original_size": 1000,
    "new_size": 400,
    "mode": "lossy",
    "quality": 78,
    "ssim": 0.973,
    "saved_percent": 60.0,
}


def _webp_report():
    from convertly_core.framework import WebpReport

    return WebpReport(original_size=1000, new_size=400, mode="lossy", quality=78, ssim=0.973)


def test_get_conversion_returns_report(client, uploaded, redis):
    created = convert(client, uploaded["id"], targets=["webp"]).json()
    assert created["report"] is None
    _succeed(redis, created["id"], report=_webp_report())

    body = client.get(f"/api/v1/conversions/{created['id']}").json()

    assert body["status"] == "succeeded"
    assert body["report"] == REPORT


def test_reused_conversion_returns_report(client, uploaded, redis):
    first = convert(client, uploaded["id"], targets=["webp"]).json()
    _succeed(redis, first["id"], report=_webp_report())

    again = convert(client, uploaded["id"], targets=["webp"])

    assert again.status_code == 202
    assert again.json()["id"] == first["id"]
    assert again.json()["report"] == REPORT


def test_other_options_are_not_reused(client, uploaded, redis):
    first = convert(client, uploaded["id"], options={"quality": 80}).json()
    _succeed(redis, first["id"])

    other = convert(client, uploaded["id"], options={"quality": 50}).json()

    assert other["id"] != first["id"]


def test_reuse_completes_the_idempotency_key(client, uploaded, redis):
    first = convert(client, uploaded["id"]).json()
    _succeed(redis, first["id"])

    one = convert(client, uploaded["id"], headers=_idem()).json()
    two = convert(client, uploaded["id"], headers=_idem()).json()

    assert one["id"] == two["id"] == first["id"]


def test_no_reuse_across_sessions(client, uploaded, make_png, redis):
    first = convert(client, uploaded["id"]).json()
    _succeed(redis, first["id"])
    other = browser_client()
    other_file = other.post("/api/v1/files", files={"file": ("cat.png", make_png())}).json()

    second = convert(other, other_file["id"])

    assert second.json()["id"] != first["id"]
    assert second.json()["status"] == "not_started"


def test_no_reuse_once_the_result_expired(client, uploaded, redis):
    first = convert(client, uploaded["id"]).json()
    _succeed(redis, first["id"], result_expires_at=1)

    second = convert(client, uploaded["id"])

    assert second.json()["id"] != first["id"]
    assert second.json()["status"] == "not_started"


def test_no_reuse_once_the_result_is_gone(client, uploaded, redis):
    first = convert(client, uploaded["id"]).json()
    _succeed(redis, first["id"])
    run(redis.delete("file:r1"))

    assert convert(client, uploaded["id"]).json()["id"] != first["id"]


def test_no_reuse_of_a_conversion_that_is_gone(client, uploaded, redis):
    first = convert(client, uploaded["id"]).json()
    _succeed(redis, first["id"])
    run(redis.delete(f"conv:{first['id']}"))

    assert convert(client, uploaded["id"]).json()["id"] != first["id"]


def test_large_input_goes_to_the_slow_queue(client, uploaded, redis, settings, use_settings):
    use_settings(settings.model_copy(update={"slow_queue_min_size": 1}))

    body = convert(client, uploaded["id"]).json()

    owner = _owner(redis, uploaded["id"])
    assert run(redis.hget(f"conv:{body['id']}", "queue")) == "slow"
    assert run(redis.lrange(f"pending:slow:{owner}", 0, -1)) == [body["id"]]
    assert run(redis.exists(f"pending:fast:{owner}")) == 0


def test_slow_converter_goes_to_the_slow_queue(client, uploaded, redis, monkeypatch):
    from convertly_core.framework import registry

    monkeypatch.setattr(registry.find("png", "jpg"), "queue", "slow")

    body = convert(client, uploaded["id"]).json()

    assert run(redis.hget(f"conv:{body['id']}", "queue")) == "slow"


def _queued_on(client, uploaded, redis):
    response = convert(client, uploaded["id"])
    assert response.status_code == 202
    return run(redis.hget(f"conv:{response.json()['id']}", "queue"))


def test_submit_without_live_workers_is_accepted_on_the_usual_queue(client, uploaded, redis):
    assert _queued_on(client, uploaded, redis) == "fast"


def test_submit_goes_to_the_preferred_queue_when_its_workers_can(
    client, uploaded, redis, add_worker
):
    add_worker("w1", "fast", ["image"])
    add_worker("w2", "slow", ["image"])
    assert _queued_on(client, uploaded, redis) == "fast"


def test_submit_moves_to_the_queue_whose_workers_can(client, uploaded, redis, add_worker):
    add_worker("w1", "fast", [])
    add_worker("w2", "slow", ["image"])
    assert _queued_on(client, uploaded, redis) == "slow"


def test_a_slow_converter_only_fast_workers_have_goes_to_fast(
    client, uploaded, redis, add_worker, monkeypatch
):
    from convertly_core.framework import registry

    monkeypatch.setattr(registry.find("png", "jpg"), "queue", "slow")
    add_worker("w1", "fast", ["image"])
    assert _queued_on(client, uploaded, redis) == "fast"


def test_submit_is_501_when_no_live_worker_can_run_it(client, uploaded, redis, add_worker):
    add_worker("w1", "fast", [])
    add_worker("w2", "slow", [])

    response = convert(client, uploaded["id"])

    assert response.status_code == 501
    error = response.json()["errors"][0]
    assert error["code"] == "missing_tool"
    assert error["message"] == "No worker can run image right now."
    assert error["target"] == {"type": "field", "name": "targets.0"}
    _nothing_created(redis)


def test_submit_accepts_a_converter_the_api_cannot_run_itself(
    client, uploaded, redis, add_worker, monkeypatch
):
    from convertly_core.framework import Module, registry

    monkeypatch.setattr(
        registry.find("png", "jpg"), "requires", (Module("no_such_module_xyz", extra="x"),)
    )
    add_worker("w1", "slow", ["image"])
    assert _queued_on(client, uploaded, redis) == "slow"


def test_workers_without_the_converters_field_do_not_block_submits(client, uploaded, redis):
    # Older workers during a rollout publish no `converters`: unknown, not "capable of nothing".
    run(redis.hset("worker:old-fast", mapping={"queue": "fast"}))
    run(redis.hset("worker:old-slow", mapping={"queue": "slow"}))
    assert _queued_on(client, uploaded, redis) == "fast"


def test_submit_waits_for_a_queue_whose_workers_are_restarting(client, uploaded, redis, add_worker):
    # Only fast workers are live and lack the converter; slow ones may have it once back.
    add_worker("w1", "fast", [])
    assert _queued_on(client, uploaded, redis) == "slow"


def test_submit_goes_to_a_queue_with_an_older_worker(client, uploaded, redis, add_worker):
    add_worker("w1", "fast", [])
    run(redis.hset("worker:old-slow", mapping={"queue": "slow"}))
    assert _queued_on(client, uploaded, redis) == "slow"


def test_a_queue_that_lists_the_converter_beats_an_unknown_one(client, uploaded, redis, add_worker):
    run(redis.hset("worker:old-fast", mapping={"queue": "fast"}))
    add_worker("w2", "slow", ["image"])
    assert _queued_on(client, uploaded, redis) == "slow"


def test_submit_emits_queued_event(client, uploaded, redis):
    response = convert(client, uploaded["id"])
    body = response.json()

    entries = run(redis.xrange(f"conv:{body['id']}:events"))
    assert [fields for _, fields in entries] == [
        {"event": "progress", "conversion_id": body["id"], "stage": "queued"}
    ]
    assert body["progress"] == {"stage": "queued", "step": None, "percent": None}
    owner = run(redis.hget(f"conv:{body['id']}", "owner"))
    assert len(run(redis.xrange(f"session:{owner}:events"))) == 1


def test_finished_conversion_reports_status_as_stage(client, uploaded, redis):
    created = convert(client, uploaded["id"]).json()
    run(redis.hset(f"conv:{created['id']}", mapping={"status": "succeeded", "result_file": "r1"}))

    body = client.get(f"/api/v1/conversions/{created['id']}").json()

    assert body["progress"]["stage"] == "succeeded"
    assert body["progress"]["percent"] == 100


def _progress(status, *, stage=None, percent=None):
    from convertly_api.conversions.schemas import ProgressOut
    from convertly_core.infra.records import ConversionRecord, ConversionStatus, ProgressStage

    record = ConversionRecord(
        id="c1",
        owner="o",
        source_file="f1",
        source_format="png",
        target="jpg",
        converter="image",
        queue="fast",
        created_at=1_000,
        expires_at=2_000,
        status=ConversionStatus(status),
        stage=None if stage is None else ProgressStage(stage),
        percent=percent,
    )
    return ProgressOut.of(record)


def test_progress_of_an_unstarted_record_is_queued():
    progress = _progress("not_started")

    assert progress.model_dump(mode="json") == {"stage": "queued", "step": None, "percent": None}


@pytest.mark.parametrize(
    ("status", "percent"), [("failed", 40), ("cancelled", 40), ("cancelled", None)]
)
def test_progress_of_a_failed_or_cancelled_record_keeps_its_last_percent(status, percent):
    progress = _progress(status, stage="converting", percent=percent)

    assert progress.stage == status
    assert progress.percent == percent


def test_progress_of_a_succeeded_record_is_100():
    progress = _progress("succeeded", stage="packaging", percent=90)

    assert progress.stage == "succeeded"
    assert progress.percent == 100


def test_submit_refuses_a_multipart_body(client):
    response = client.post(
        "/api/v1/conversions",
        files={"file": ("cat.png", b"PNGDATA", "image/png")},
        data={"targets": "jpg"},
    )

    assert response.status_code == 400
