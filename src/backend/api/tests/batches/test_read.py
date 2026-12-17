"""Reading batches: one batch, its item pages and the session's list."""

import asyncio
import json
from http import HTTPStatus

from convertly_api.common.urls import API_V1
from convertly_core.infra import keys


def run(coro):
    return asyncio.run(coro)


def item_ids(batch):
    return [item["id"] for item in batch["items"]["items"]]


def test_get_batch_reports_counts_from_the_items(client, batch_of_three, redis):
    first = item_ids(batch_of_three)[0]
    run(redis.hset(keys.conv(first), mapping={"status": "succeeded", "percent": "100"}))
    body = client.get(f"{API_V1}/batches/{batch_of_three['id']}").json()
    assert body["counts"]["succeeded"] == 1
    assert body["counts"]["queued"] == 2
    assert body["percent"] == 33
    assert body["status"] == "in_progress"


def test_item_pages_keep_submit_order(client, batch_of_three):
    ids = item_ids(batch_of_three)
    page = client.get(f"{API_V1}/batches/{batch_of_three['id']}/items?limit=2").json()
    assert [item["id"] for item in page["items"]] == ids[:2]
    rest = client.get(page["next"]).json()
    assert [item["id"] for item in rest["items"]] == ids[2:]
    assert rest["next"] is None


def test_gone_item_counts_as_failed(client, batch_of_three, redis):
    run(redis.delete(keys.conv(item_ids(batch_of_three)[1])))
    body = client.get(f"{API_V1}/batches/{batch_of_three['id']}").json()
    assert body["counts"]["failed"] == 1
    assert body["counts"]["total"] == 3
    assert len(body["items"]["items"]) == 2


def test_list_batches_newest_first(client, uploaded_many, submit):
    first_file, second_file = uploaded_many(2)
    older = submit(file_ids=[first_file], targets=["jpg"]).json()
    newer = submit(file_ids=[second_file], targets=["jpg"]).json()
    body = client.get(f"{API_V1}/batches").json()
    assert [batch["id"] for batch in body["items"]] == [newer["id"], older["id"]]
    assert "items" not in body["items"][0]


def test_list_without_a_session_is_empty(client):
    client.cookies.clear()
    assert client.get(f"{API_V1}/batches").json()["items"] == []


def test_another_sessions_batch_is_404(client, batch_of_three):
    client.cookies.clear()
    assert (
        client.get(f"{API_V1}/batches/{batch_of_three['id']}").status_code == HTTPStatus.NOT_FOUND
    )
    items = client.get(f"{API_V1}/batches/{batch_of_three['id']}/items")
    assert items.status_code == HTTPStatus.NOT_FOUND


def test_archive_href_only_once_final_with_a_success(client, batch_of_three, redis):
    href = f"{API_V1}/batches/{batch_of_three['id']}"
    assert client.get(href).json()["archive"] is None
    run(redis.hset(keys.conv(item_ids(batch_of_three)[0]), "status", "succeeded"))
    run(redis.hset(keys.batch(batch_of_three["id"]), "status", "partially_succeeded"))
    assert client.get(href).json()["archive"] == f"{href}/archive"


def test_reads_use_the_counts_the_scheduler_published(client, batch_of_three, redis):
    published = {
        "total": 3,
        "held": 0,
        "queued": 0,
        "running": 2,
        "succeeded": 1,
        "failed": 0,
        "cancelled": 0,
        "skipped": 0,
        "percent": 60,
    }
    asyncio.run(redis.hset(keys.batch(batch_of_three["id"]), "summary", json.dumps(published)))
    one = client.get(f"{API_V1}/batches/{batch_of_three['id']}").json()
    listed = client.get(f"{API_V1}/batches").json()["items"][0]
    assert (one["counts"]["running"], one["percent"]) == (2, 60)
    assert (listed["counts"]["running"], listed["percent"]) == (2, 60)
