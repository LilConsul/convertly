"""DELETE /v1/batches/{id}: cancel the items that have not finished."""

import asyncio
from http import HTTPStatus

from convertly_api.common.urls import API_V1
from convertly_core.infra import keys


def run(coro):
    return asyncio.run(coro)


def statuses(redis, batch):
    return [run(redis.hget(keys.conv(i["id"]), "status")) for i in batch["items"]["items"]]


def test_delete_cancels_held_and_queued_items(
    client, uploaded_many, submit, settings, use_settings, redis
):
    use_settings(settings.model_copy(update={"max_active_conversions": 2}))
    batch = submit(file_ids=uploaded_many(5), targets=["jpg"]).json()
    response = client.delete(f"{API_V1}/batches/{batch['id']}")
    assert response.status_code == HTTPStatus.OK
    assert response.json()["counts"]["cancelled"] == 5
    assert statuses(redis, batch) == ["cancelled"] * 5
    assert run(redis.hget(keys.batch(batch["id"]), "cancel")) == "1"
    assert run(redis.llen(keys.batch_held(batch["id"]))) == 0
    assert run(redis.keys("convs:active:*")) == [] or all(
        run(redis.scard(k)) == 0 for k in run(redis.keys("convs:active:*"))
    )


def test_delete_with_a_running_item_is_202(client, batch_of_three, redis):
    first = batch_of_three["items"]["items"][0]["id"]
    run(redis.hset(keys.conv(first), "status", "in_progress"))
    response = client.delete(f"{API_V1}/batches/{batch_of_three['id']}")
    assert response.status_code == HTTPStatus.ACCEPTED
    assert response.headers["Retry-After"] == "1"
    assert run(redis.hget(keys.conv(first), "cancel")) == "1"
    assert statuses(redis, batch_of_three)[1:] == ["cancelled", "cancelled"]


def test_delete_keeps_succeeded_results(client, batch_of_three, redis):
    first = batch_of_three["items"]["items"][0]["id"]
    run(redis.hset(keys.conv(first), mapping={"status": "succeeded", "result_file": "r1"}))
    client.delete(f"{API_V1}/batches/{batch_of_three['id']}")
    assert run(redis.hget(keys.conv(first), "status")) == "succeeded"
    assert run(redis.hget(keys.conv(first), "result_file")) == "r1"


def test_delete_of_a_finished_batch_is_200_and_changes_nothing(
    client, batch_of_three, finish_batch, redis
):
    finish_batch(batch_of_three, ["1.jpg", "2.jpg", "3.jpg"])
    response = client.delete(f"{API_V1}/batches/{batch_of_three['id']}")
    assert response.status_code == HTTPStatus.OK
    assert statuses(redis, batch_of_three) == ["succeeded"] * 3


def test_delete_of_another_sessions_batch_is_404(client, batch_of_three):
    client.cookies.clear()
    response = client.delete(f"{API_V1}/batches/{batch_of_three['id']}")
    assert response.status_code == HTTPStatus.NOT_FOUND
