"""GET /v1/batches/{id}/archive: every succeeded result as one zip, generated on the fly."""

import asyncio
import io
import zipfile
from http import HTTPStatus

from convertly_api.common.urls import API_V1


def archive(client, batch):
    return client.get(f"{API_V1}/batches/{batch['id']}/archive")


def names_in(response):
    return zipfile.ZipFile(io.BytesIO(response.content)).namelist()


def test_archive_holds_every_success(client, batch_of_three, finish_batch):
    finish_batch(batch_of_three, ["one.jpg", "two.jpg", "three.jpg"])
    response = archive(client, batch_of_three)
    assert response.status_code == HTTPStatus.OK
    assert response.headers["content-type"] == "application/zip"
    disposition = response.headers["content-disposition"]
    assert disposition == f'attachment; filename="{batch_of_three["id"]}.zip"'
    assert sorted(names_in(response)) == ["one.jpg", "three.jpg", "two.jpg"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        assert zf.read("one.jpg")[:8] == b"\x89PNG\r\n\x1a\n"  # the shared source blob


def test_clashing_and_expired_results(client, batch_of_three, finish_batch, redis):
    finish_batch(batch_of_three, ["a.webp", "a.webp", "gone.webp"])
    asyncio.run(redis.delete(f"file:res-{batch_of_three['id']}-2"))
    response = archive(client, batch_of_three)
    assert response.status_code == HTTPStatus.OK
    assert names_in(response) == ["a.webp", "a-1.webp"]  # numbered like the CLI


def test_archive_keeps_zip_folders_and_numbers_clashes(client, batch_of_three, finish_batch):
    finish_batch(batch_of_three, ["photos/a.webp", "photos/a.webp", "b.webp"])
    response = archive(client, batch_of_three)
    assert response.status_code == HTTPStatus.OK
    assert names_in(response) == ["photos/a.webp", "photos/a-1.webp", "b.webp"]


def test_archive_has_no_etag_or_ranges(client, batch_of_three, finish_batch):
    finish_batch(batch_of_three, ["1.jpg", "2.jpg", "3.jpg"])
    response = archive(client, batch_of_three)
    assert "etag" not in response.headers
    assert "accept-ranges" not in response.headers


def test_archive_before_final_is_409(client, batch_of_three):
    response = archive(client, batch_of_three)
    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["errors"][0]["code"] == "batch_not_finished"


def test_archive_without_success_is_404(client, batch_of_three, finish_batch):
    finish_batch(batch_of_three, ["", "", ""], ["failed"] * 3, final="failed")
    assert archive(client, batch_of_three).status_code == HTTPStatus.NOT_FOUND


def test_another_sessions_archive_is_404(client, batch_of_three, finish_batch):
    finish_batch(batch_of_three, ["1.jpg", "2.jpg", "3.jpg"])
    client.cookies.clear()
    assert archive(client, batch_of_three).status_code == HTTPStatus.NOT_FOUND
