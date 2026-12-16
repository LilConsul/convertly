"""POST /v1/batches: a batch of conversions from uploaded files."""

import asyncio
from http import HTTPStatus

from convertly_api.common.urls import API_V1
from convertly_core.infra import keys

COUNTS_ZERO = {
    "total": 0,
    "skipped": 0,
    "held": 0,
    "queued": 0,
    "running": 0,
    "succeeded": 0,
    "failed": 0,
    "cancelled": 0,
}


def counts(**changes):
    return COUNTS_ZERO | changes


def run(coro):
    return asyncio.run(coro)


def test_create_answers_202_with_location(uploaded_many, submit):
    response = submit(file_ids=uploaded_many(3), targets=["jpg"])
    assert response.status_code == HTTPStatus.ACCEPTED
    body = response.json()
    assert response.headers["Location"] == f"{API_V1}/batches/{body['id']}"
    assert response.headers["Retry-After"] == "1"
    assert body["status"] == "in_progress"
    assert body["counts"] == counts(total=3, queued=3)
    assert [item["batch_id"] for item in body["items"]["items"]] == [body["id"]] * 3


def test_items_beyond_free_slots_are_held(uploaded_many, submit, settings, use_settings):
    use_settings(settings.model_copy(update={"max_active_conversions": 2}))
    body = submit(file_ids=uploaded_many(5), targets=["jpg"]).json()
    assert body["counts"] == counts(total=5, held=3, queued=2)
    stages = [item["progress"]["stage"] for item in body["items"]["items"]]
    assert stages == ["queued", "queued", "held", "held", "held"]


def test_held_items_are_not_queued(uploaded_many, submit, settings, use_settings, redis):
    use_settings(settings.model_copy(update={"max_active_conversions": 1}))
    body = submit(file_ids=uploaded_many(3), targets=["jpg"]).json()
    ids = [item["id"] for item in body["items"]["items"]]
    [active_key] = run(redis.keys("convs:active:*"))
    owner = active_key.removeprefix("convs:active:")
    assert run(redis.smembers(active_key)) == {ids[0]}
    assert run(redis.lrange(keys.pending("fast", owner), 0, -1)) == [ids[0]]
    assert run(redis.lrange(keys.batch_held(body["id"]), 0, -1)) == ids[1:]


def test_targets_times_files_make_items(uploaded_many, submit):
    body = submit(file_ids=uploaded_many(2), targets=["jpg", "webp"]).json()
    assert body["counts"]["total"] == 4
    assert sorted(item["target"] for item in body["items"]["items"]) == [
        "jpg",
        "jpg",
        "webp",
        "webp",
    ]


def test_item_overrides_replace_the_defaults(uploaded_many, submit):
    a, b = uploaded_many(2)
    response = submit(
        targets=["jpg"],
        options={"quality": 50},
        items=[{"file_id": a}, {"file_id": b, "targets": ["webp"], "options": {}}],
    )
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    body = response.json()
    first, second = body["items"]["items"]
    assert (first["target"], first["options"]) == ("jpg", {"quality": 50})
    assert (second["target"], second["options"]) == ("webp", {})


def test_duplicate_pairs_make_one_item(uploaded_many, submit):
    [a] = uploaded_many(1)
    body = submit(file_ids=[a, a], targets=["jpg"]).json()
    assert body["counts"]["total"] == 1


def test_invalid_item_is_400_naming_it_and_stores_nothing(uploaded_many, submit, redis):
    a, b = uploaded_many(2)
    response = submit(
        items=[
            {"file_id": a, "targets": ["jpg"]},
            {"file_id": b, "targets": ["jpg"], "options": {"quality": 999}},
        ]
    )
    assert response.status_code == HTTPStatus.BAD_REQUEST
    error = response.json()["errors"][0]
    assert error["code"] == "invalid_options"
    assert error["target"] == {"type": "field", "name": "items[1].options.quality"}
    assert run(redis.keys("batch:*")) == []
    assert run(redis.keys("conv:*")) == []


def test_same_format_and_unsupported_pairs_are_skipped_not_refused(uploaded_many, submit):
    [a] = uploaded_many(1)
    response = submit(file_ids=[a], targets=["png", "mp3", "jpg"])
    assert response.status_code == HTTPStatus.ACCEPTED
    body = response.json()
    assert body["counts"] == counts(total=3, queued=1, skipped=2)
    assert [(s["target"], s["code"]) for s in body["skipped"]] == [
        ("png", "same_format"),
        ("mp3", "unsupported"),
    ]
    assert [item["target"] for item in body["items"]["items"]] == ["jpg"]


def test_a_batch_with_nothing_to_convert_is_400(uploaded_many, submit, redis):
    [a] = uploaded_many(1)
    response = submit(file_ids=[a], targets=["png"])
    assert response.status_code == HTTPStatus.BAD_REQUEST
    error = response.json()["errors"][0]
    assert error["code"] == "unsupported"
    assert error["target"] == {"type": "field", "name": "targets"}
    assert run(redis.keys("batch:*")) == []


def test_an_option_no_converter_has_is_400(uploaded_many, submit):
    [a] = uploaded_many(1)
    response = submit(file_ids=[a], targets=["jpg"], options={"qualty": 50})
    assert response.status_code == HTTPStatus.BAD_REQUEST
    error = response.json()["errors"][0]
    assert error["code"] == "invalid_options"
    assert error["target"] == {"type": "field", "name": "options.qualty"}


def test_too_many_items_is_batch_too_large(uploaded_many, submit, settings, use_settings):
    use_settings(settings.model_copy(update={"max_batch_items": 2}))
    response = submit(file_ids=uploaded_many(3), targets=["jpg"])
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json()["errors"][0]["code"] == "batch_too_large"


def test_too_many_bytes_is_batch_too_large(uploaded_many, submit, settings, use_settings):
    use_settings(settings.model_copy(update={"max_batch_bytes": 10}))
    response = submit(file_ids=uploaded_many(2), targets=["jpg"])
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json()["errors"][0]["code"] == "batch_too_large"


def test_another_sessions_file_is_404(uploaded_many, submit, client):
    [a] = uploaded_many(1)
    client.cookies.clear()
    response = submit(file_ids=[a], targets=["jpg"])
    assert response.status_code == HTTPStatus.NOT_FOUND


def test_exactly_one_of_file_ids_or_items(uploaded_many, submit):
    [a] = uploaded_many(1)
    both = submit(file_ids=[a], items=[{"file_id": a}], targets=["jpg"])
    neither = submit(targets=["jpg"])
    no_targets = submit(file_ids=[a])
    assert {both.status_code, neither.status_code, no_targets.status_code} == {
        HTTPStatus.BAD_REQUEST
    }


def test_reused_conversion_counts_as_succeeded(uploaded_many, submit, client, redis):
    [a] = uploaded_many(1)
    conv = client.post(f"{API_V1}/conversions", json={"file_id": a, "targets": ["jpg"]}).json()
    _succeed(redis, conv["id"], a)
    body = submit(file_ids=[a], targets=["jpg"]).json()
    assert body["counts"] == counts(total=1, succeeded=1)
    assert body["items"]["items"][0]["id"] == conv["id"]


def _succeed(redis, conv_id, source_id):
    """Mark a conversion succeeded with a result file, the way SUCCEED leaves it."""
    reuse_key = run(redis.hget(keys.conv(conv_id), "reuse_key"))
    owner = run(redis.hget(keys.conv(conv_id), "owner"))
    source = run(redis.hgetall(keys.file(source_id)))
    result = {**source, "kind": "result", "name": "cat.jpg", "format": "jpg"}
    run(redis.hset(keys.file("res1"), mapping=result))
    run(redis.hset(keys.conv(conv_id), mapping={"status": "succeeded", "result_file": "res1"}))
    run(redis.set(keys.reuse(owner, reuse_key), conv_id))


def test_held_source_cannot_be_deleted(uploaded_many, submit, client, settings, use_settings):
    use_settings(settings.model_copy(update={"max_active_conversions": 1}))
    a, b = uploaded_many(2)
    submit(file_ids=[a, b], targets=["jpg"])
    response = client.delete(f"{API_V1}/files/{b}")
    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["errors"][0]["code"] == "file_in_use"


def test_idempotent_retry_returns_the_same_batch(uploaded_many, submit):
    ids = uploaded_many(2)
    first = submit(file_ids=ids, targets=["jpg"], headers={"Idempotency-Key": "k1"}).json()
    again = submit(file_ids=ids, targets=["jpg"], headers={"Idempotency-Key": "k1"}).json()
    assert again["id"] == first["id"]


def test_several_targets_on_conversions_point_to_batches(uploaded_many, client):
    [a] = uploaded_many(1)
    body = {"file_id": a, "targets": ["jpg", "webp"]}
    response = client.post(f"{API_V1}/conversions", json=body)
    assert "POST /api/v1/batches" in response.json()["errors"][0]["message"]


def test_an_item_without_any_target_is_400_naming_it(uploaded_many, submit, redis):
    a, b = uploaded_many(2)
    response = submit(items=[{"file_id": a, "targets": ["jpg"]}, {"file_id": b}])
    assert response.status_code == HTTPStatus.BAD_REQUEST
    error = response.json()["errors"][0]
    assert error["code"] == "invalid_field"
    assert error["target"] == {"type": "field", "name": "items[1].targets"}
    assert run(redis.keys("batch:*")) == []


def test_create_keeps_the_owners_batch_index_from_expiring(uploaded_many, submit, redis):
    a, b = uploaded_many(2)
    first = submit(file_ids=[a], targets=["jpg"]).json()
    [index] = run(redis.keys("batches:owner:*"))
    run(redis.pexpire(index, 60_000))  # as finish_batch leaves it after the first batch ended
    submit(file_ids=[b], targets=["jpg"])
    assert run(redis.pttl(index)) == -1
    assert first["id"] in run(redis.zrange(index, 0, -1))


def test_an_item_no_live_worker_can_run_is_501_naming_it(uploaded_many, submit, add_worker, redis):
    add_worker("w1", "fast", ["nothing"])
    add_worker("w2", "slow", ["nothing"])
    [a] = uploaded_many(1)
    response = submit(file_ids=[a], targets=["jpg"])
    assert response.status_code == HTTPStatus.NOT_IMPLEMENTED
    error = response.json()["errors"][0]
    assert error["code"] == "missing_tool"
    assert error["target"] == {"type": "field", "name": "file_ids[0].targets.0"}
    assert run(redis.keys("batch:*")) == []
