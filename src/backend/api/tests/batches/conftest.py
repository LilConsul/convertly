"""Fixtures for the batch tests: several distinct uploads and a batch made of them."""

import pytest

from convertly_api.common.urls import API_V1


@pytest.fixture
def uploaded_many(client, make_png):
    """``upload(n)``: upload `n` PNGs with distinct content; returns their ids in order."""

    def upload(n: int) -> list[str]:
        ids: list[str] = []
        for i in range(n):
            png = make_png((i % 256, i // 256, 7))
            response = client.post(f"{API_V1}/files", files={"file": (f"cat{i}.png", png)})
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
