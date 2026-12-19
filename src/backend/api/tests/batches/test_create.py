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


def test_create_counts_the_batch(uploaded_many, submit, redis):
    submit(file_ids=uploaded_many(2), targets=["jpg"])
    assert run(redis.hgetall(keys.metrics("batches"))) == {"created|files": "1"}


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
    first_file, second_file = uploaded_many(2)
    response = submit(
        targets=["jpg"],
        options={"quality": 50},
        items=[
            {"file_id": first_file},
            {"file_id": second_file, "targets": ["webp"], "options": {}},
        ],
    )
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    body = response.json()
    first, second = body["items"]["items"]
    assert (first["target"], first["options"]) == ("jpg", {"quality": 50})
    assert (second["target"], second["options"]) == ("webp", {})


def test_duplicate_pairs_make_one_item(uploaded_many, submit):
    [first_file] = uploaded_many(1)
    body = submit(file_ids=[first_file, first_file], targets=["jpg"]).json()
    assert body["counts"]["total"] == 1


def test_invalid_item_is_400_naming_it_and_stores_nothing(uploaded_many, submit, redis):
    first_file, second_file = uploaded_many(2)
    response = submit(
        items=[
            {"file_id": first_file, "targets": ["jpg"]},
            {"file_id": second_file, "targets": ["jpg"], "options": {"quality": 999}},
        ]
    )
    assert response.status_code == HTTPStatus.BAD_REQUEST
    error = response.json()["errors"][0]
    assert error["code"] == "invalid_options"
    assert error["target"] == {"type": "field", "name": "items[1].options.quality"}
    assert run(redis.keys("batch:*")) == []
    assert run(redis.keys("conv:*")) == []


def test_same_format_and_unsupported_pairs_are_skipped_not_refused(uploaded_many, submit):
    [first_file] = uploaded_many(1)
    response = submit(file_ids=[first_file], targets=["png", "mp3", "jpg"])
    assert response.status_code == HTTPStatus.ACCEPTED
    body = response.json()
    assert body["counts"] == counts(total=3, queued=1, skipped=2)
    assert [(pair["target"], pair["code"]) for pair in body["skipped"]] == [
        ("png", "same_format"),
        ("mp3", "unsupported"),
    ]
    assert [item["target"] for item in body["items"]["items"]] == ["jpg"]


def test_a_batch_with_nothing_to_convert_is_400(uploaded_many, submit, redis):
    [first_file] = uploaded_many(1)
    response = submit(file_ids=[first_file], targets=["png"])
    assert response.status_code == HTTPStatus.BAD_REQUEST
    error = response.json()["errors"][0]
    assert error["code"] == "unsupported"
    assert error["target"] == {"type": "field", "name": "targets"}
    assert run(redis.keys("batch:*")) == []


def test_an_option_no_converter_has_is_400(uploaded_many, submit):
    [first_file] = uploaded_many(1)
    response = submit(file_ids=[first_file], targets=["jpg"], options={"qualty": 50})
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
    [first_file] = uploaded_many(1)
    client.cookies.clear()
    response = submit(file_ids=[first_file], targets=["jpg"])
    assert response.status_code == HTTPStatus.NOT_FOUND


def test_exactly_one_of_file_ids_or_items(uploaded_many, submit):
    [first_file] = uploaded_many(1)
    both = submit(file_ids=[first_file], items=[{"file_id": first_file}], targets=["jpg"])
    neither = submit(targets=["jpg"])
    no_targets = submit(file_ids=[first_file])
    assert {both.status_code, neither.status_code, no_targets.status_code} == {
        HTTPStatus.BAD_REQUEST
    }


def test_reused_conversion_counts_as_succeeded(uploaded_many, submit, client, redis):
    [first_file] = uploaded_many(1)
    conv = client.post(
        f"{API_V1}/conversions", json={"file_id": first_file, "targets": ["jpg"]}
    ).json()
    _succeed(redis, conv["id"], first_file)
    body = submit(file_ids=[first_file], targets=["jpg"]).json()
    assert body["counts"] == counts(total=1, succeeded=1)
    assert body["items"]["items"][0]["id"] == conv["id"]


def test_a_reused_item_shows_the_batch_that_lists_it(uploaded_many, submit, client, redis):
    [first_file] = uploaded_many(1)
    earlier = submit(file_ids=[first_file], targets=["jpg"]).json()
    [item] = earlier["items"]["items"]
    _succeed(redis, item["id"], first_file)
    later = submit(file_ids=[first_file], targets=["jpg"]).json()
    [reused] = later["items"]["items"]
    assert reused["id"] == item["id"]
    assert reused["batch_id"] == later["id"]
    page = client.get(f"{API_V1}/batches/{later['id']}/items").json()
    assert page["items"][0]["batch_id"] == later["id"]
    # Read on its own, it is still the item of the batch that created it.
    single = client.get(f"{API_V1}/conversions/{item['id']}").json()
    assert single["batch_id"] == earlier["id"]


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
    first_file, second_file = uploaded_many(2)
    submit(file_ids=[first_file, second_file], targets=["jpg"])
    response = client.delete(f"{API_V1}/files/{second_file}")
    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["errors"][0]["code"] == "file_in_use"


def test_idempotent_retry_returns_the_same_batch(uploaded_many, submit, redis):
    ids = uploaded_many(2)
    first = submit(file_ids=ids, targets=["jpg"], headers={"Idempotency-Key": "k1"}).json()
    again = submit(file_ids=ids, targets=["jpg"], headers={"Idempotency-Key": "k1"}).json()
    assert again["id"] == first["id"]
    run(redis.delete(keys.file(ids[0])))
    expired = submit(file_ids=ids, targets=["jpg"], headers={"Idempotency-Key": "k1"})
    assert expired.status_code == HTTPStatus.NOT_FOUND


def test_overridden_defaults_still_count_for_idempotency(uploaded_many, submit):
    [file_id] = uploaded_many(1)
    items = [{"file_id": file_id, "targets": ["jpg"], "options": {}}]
    headers = {"Idempotency-Key": "overridden"}
    first = submit(items=items, options={"quality": 70}, headers=headers)
    retry = submit(items=items, options={"quality": 80}, headers=headers)

    assert first.status_code == HTTPStatus.ACCEPTED
    assert retry.status_code == HTTPStatus.CONFLICT
    assert retry.json()["errors"][0]["code"] == "idempotency_key_reused"


def test_several_targets_on_conversions_make_the_same_batch_as_post_batches(uploaded_many, client):
    [first_file] = uploaded_many(1)
    body = {"file_id": first_file, "targets": ["jpg", "webp"]}
    response = client.post(f"{API_V1}/conversions", json=body)
    assert response.status_code == HTTPStatus.ACCEPTED
    batch = response.json()
    assert response.headers["Location"] == f"{API_V1}/batches/{batch['id']}"
    assert batch["counts"] == counts(total=2, queued=2)


def test_an_item_without_any_target_is_400_naming_it(uploaded_many, submit, redis):
    first_file, second_file = uploaded_many(2)
    response = submit(items=[{"file_id": first_file, "targets": ["jpg"]}, {"file_id": second_file}])
    assert response.status_code == HTTPStatus.BAD_REQUEST
    error = response.json()["errors"][0]
    assert error["code"] == "invalid_field"
    assert error["target"] == {"type": "field", "name": "items[1].targets"}
    assert run(redis.keys("batch:*")) == []


def test_create_keeps_the_owners_batch_index_from_expiring(uploaded_many, submit, redis):
    first_file, second_file = uploaded_many(2)
    first = submit(file_ids=[first_file], targets=["jpg"]).json()
    [index] = run(redis.keys("batches:owner:*"))
    run(redis.pexpire(index, 60_000))  # as finish_batch leaves it after the first batch ended
    submit(file_ids=[second_file], targets=["jpg"])
    assert run(redis.pttl(index)) == -1
    assert first["id"] in run(redis.zrange(index, 0, -1))


def test_a_pair_no_worker_can_run_fails_alone(uploaded_many, submit, add_worker):
    add_worker("w1", "fast", ["image"])
    add_worker("w2", "slow", ["image"])  # nobody has `webp`, which turns PNG into WebP
    [file_id] = uploaded_many(1)
    response = submit(file_ids=[file_id], targets=["jpg", "webp"])
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    body = response.json()
    assert body["counts"] == counts(total=2, queued=1, failed=1)
    assert body["failed"] == [
        {
            "file_id": file_id,
            "target": "webp",
            "code": "missing_tool",
            "message": "No worker can run webp right now.",
        }
    ]
    assert [item["target"] for item in body["items"]["items"]] == ["jpg"]


def test_a_batch_no_worker_can_run_at_all_is_501(uploaded_many, submit, add_worker, redis):
    add_worker("w1", "fast", [])
    add_worker("w2", "slow", [])
    response = submit(file_ids=uploaded_many(1), targets=["jpg"])
    assert response.status_code == HTTPStatus.NOT_IMPLEMENTED
    assert response.json()["errors"][0]["code"] == "missing_tool"
    assert run(redis.keys("batch:*")) == []


def test_pairs_equal_once_fitted_make_one_item(uploaded_many, submit):
    [file_id] = uploaded_many(1)
    # `quality` applies to JPEG only, so the BMP pair leaves it out: both are one conversion.
    response = submit(
        items=[
            {"file_id": file_id, "targets": ["bmp"]},
            {"file_id": file_id, "targets": ["bmp"], "options": {"quality": 50}},
        ]
    )
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    body = response.json()
    assert body["counts"]["total"] == 1
    assert body["items"]["items"][0]["options"] == {}


def test_an_unknown_option_reads_as_in_the_cli(uploaded_many, submit):
    response = submit(file_ids=uploaded_many(1), targets=["jpg"], options={"qualty": 50})
    assert response.status_code == HTTPStatus.BAD_REQUEST
    error = response.json()["errors"][0]
    assert error["message"].endswith("No such option 'qualty'. Did you mean 'quality'?")
    assert error["target"] == {"type": "field", "name": "options.qualty"}


def test_open_batches_are_capped_per_session(
    uploaded_many, submit, settings, use_settings, finish_batch, redis
):
    use_settings(settings.model_copy(update={"max_open_batches": 1}))
    first_file, second_file = uploaded_many(2)
    first = submit(file_ids=[first_file], targets=["jpg"]).json()
    refused = submit(file_ids=[second_file], targets=["jpg"])
    assert refused.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert refused.json()["errors"][0]["code"] == "open_batches_limit"
    assert refused.headers["Retry-After"]
    assert run(redis.smembers(keys.BATCHES_OPEN)) == {first["id"]}
    # Once the first batch is final (its finish lost here), the session may submit again.
    finish_batch(first, ["cat.jpg"])
    assert submit(file_ids=[second_file], targets=["jpg"]).status_code == HTTPStatus.ACCEPTED


def test_a_conversion_and_a_batch_key_never_collide(uploaded_many, submit, client):
    [file_id] = uploaded_many(1)
    single = client.post(
        f"{API_V1}/conversions",
        json={"file_id": file_id, "targets": ["jpg"]},
        headers={"Idempotency-Key": "batch:k"},
    )
    assert single.status_code == HTTPStatus.ACCEPTED
    batch = submit(file_ids=[file_id], targets=["bmp"], headers={"Idempotency-Key": "k"})
    assert batch.status_code == HTTPStatus.ACCEPTED, batch.json()
