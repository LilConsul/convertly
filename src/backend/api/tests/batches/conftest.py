"""Fixtures for the batch tests: several distinct uploads and a batch made of them."""

import asyncio

import pytest

from convertly_api.common.urls import API_V1


@pytest.fixture
def uploaded_many(client, make_png):
    """``upload(count)``: upload `count` PNGs with distinct content; returns their ids in order."""

    def upload(count: int) -> list[str]:
        ids: list[str] = []
        for index in range(count):
            png = make_png((index % 256, index // 256, 7))
            response = client.post(f"{API_V1}/files", files={"file": (f"cat{index}.png", png)})
            ids.append(response.json()["id"])
        return ids

    return upload


@pytest.fixture
def submit(client):
    """``submit(**body)``: POST /batches; returns the response."""

    def post(headers=None, **body):
        return client.post(f"{API_V1}/batches", json=body, headers=headers or {})

    return post


@pytest.fixture
def batch_of_three(uploaded_many, submit):
    """A batch of three PNG -> JPG items; its BatchOut body."""
    return submit(file_ids=uploaded_many(3), targets=["jpg"]).json()


@pytest.fixture
def finish_batch(redis):
    """``finish(batch, names, statuses=None)``: finish every item as given and the batch with it.

    A succeeded item gets a result file named from `names`, sharing its source's blob.
    """

    def finish(batch, names, statuses=None, final="succeeded"):
        items = batch["items"]["items"]
        statuses = statuses or ["succeeded"] * len(items)
        for index, (item, name, status) in enumerate(zip(items, names, statuses, strict=True)):
            mapping = {"status": status}
            if status == "succeeded":
                source = asyncio.run(redis.hgetall(f"file:{item['source']['file_id']}"))
                result_id = f"res-{batch['id']}-{index}"
                result = {**source, "kind": "result", "name": name}
                asyncio.run(redis.hset(f"file:{result_id}", mapping=result))
                mapping["result_file"] = result_id
            asyncio.run(redis.hset(f"conv:{item['id']}", mapping=mapping))
        asyncio.run(redis.hset(f"batch:{batch['id']}", "status", final))
        return batch

    return finish
