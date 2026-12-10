import asyncio
import base64

import pytest
from fastapi import HTTPException
from starlette.datastructures import URL

from convertly_api.common import pagination
from convertly_api.common.errors import InvalidPageTokenHttpError
from convertly_api.common.pagination import Cursor, Page, walk_index

KEY = "index"


def run(coro):
    return asyncio.run(coro)


def _b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def test_cursor_round_trips():
    cursor = Cursor(score=1_796_900_000_000, id="c1")

    assert Cursor.decode(cursor.encode()) == cursor


def test_cursor_token_format_is_unchanged():
    """``<score>:<id>`` in URL-safe base64 without padding, as the tokens already handed out."""
    assert Cursor(score=1_796_900_000_000, id="c1").encode() == "MTc5NjkwMDAwMDAwMDpjMQ"


@pytest.mark.parametrize(
    "token", ["!!!", _b64("no-colon"), _b64("soon:c1"), _b64("12:"), "é", _b64("-1:c1")]
)
def test_malformed_token_is_an_invalid_start(token):
    with pytest.raises(InvalidPageTokenHttpError) as caught:
        Cursor.decode(token)

    assert isinstance(caught.value, HTTPException)
    [error] = caught.value.errors
    assert error.code == "invalid_field"
    assert error.target is not None
    assert (error.target.type, error.target.name) == ("parameter", "start")


class Item:
    def __init__(self, item_id, *, kind="a"):
        self.id = item_id
        self.kind = kind


def store(redis, entries, *, kinds=None):
    """Index `entries` ({id: score}); every id has a record unless it starts with ``gone``."""
    run(redis.zadd(KEY, entries))
    kinds = kinds or {}
    return {i: Item(i, kind=kinds.get(i, "a")) for i in entries if not i.startswith("gone")}


def loader(records, calls=None, before=None):
    async def load(ids):
        if before is not None:
            await before(len(calls or ()))
        if calls is not None:
            calls.append(list(ids))
        return [records.get(i) for i in ids]

    return load


def ids_of(items):
    return [item.id for item in items]


def walk_all(redis, load, *, limit, keep=None):
    """Every id the pages return, following the cursor."""
    seen, after = [], None
    while True:
        items, after = run(walk_index(redis, KEY, after=after, limit=limit, load=load, keep=keep))
        seen += ids_of(items)
        if after is None:
            return seen


def test_walk_orders_by_score_then_id_descending(redis):
    records = store(redis, {"b": 2, "a": 2, "c": 1, "d": 3})

    items, after = run(walk_index(redis, KEY, after=None, limit=10, load=loader(records)))

    assert ids_of(items) == ["d", "b", "a", "c"]
    assert after is None


def test_walk_returns_the_cursor_after_the_last_item_when_more_follow(redis):
    records = store(redis, {"a": 3, "b": 2, "c": 1})

    items, after = run(walk_index(redis, KEY, after=None, limit=2, load=loader(records)))

    assert ids_of(items) == ["a", "b"]
    assert after == Cursor(score=2, id="b")


def test_walk_last_page_exactly_full_has_no_next(redis):
    records = store(redis, {"a": 2, "b": 1})

    items, after = run(walk_index(redis, KEY, after=None, limit=2, load=loader(records)))

    assert ids_of(items) == ["a", "b"]
    assert after is None


@pytest.mark.parametrize("chunk", [1, 2, 3, 100])
def test_ties_in_one_score_split_across_pages(redis, monkeypatch, chunk):
    monkeypatch.setattr(pagination, "CHUNK", chunk)
    records = store(redis, {f"s{n}": 5 for n in range(7)} | {"older": 4, "newer": 6})

    seen = walk_all(redis, loader(records), limit=3)

    assert seen == ["newer", *(f"s{n}" for n in range(6, -1, -1)), "older"]


def test_gone_ids_are_skipped_and_removed(redis, monkeypatch):
    monkeypatch.setattr(pagination, "CHUNK", 2)
    records = store(redis, {"a": 5, "gone1": 4, "b": 3, "gone2": 2, "c": 1})

    items, after = run(walk_index(redis, KEY, after=None, limit=3, load=loader(records)))

    assert ids_of(items) == ["a", "b", "c"]
    assert after is None
    assert run(redis.zrange(KEY, 0, -1)) == ["c", "b", "a"]


def test_keep_filters_and_the_page_fills_past_skipped_records(redis, monkeypatch):
    monkeypatch.setattr(pagination, "CHUNK", 2)
    kinds = {"a": "x", "b": "y", "c": "x", "d": "y", "e": "x"}
    records = store(redis, {"a": 5, "b": 4, "c": 3, "d": 2, "e": 1}, kinds=kinds)

    def keep(item):
        return item.kind == "x"

    items, after = run(walk_index(redis, KEY, after=None, limit=2, load=loader(records), keep=keep))

    assert ids_of(items) == ["a", "c"]
    assert after == Cursor(score=3, id="c")
    assert walk_all(redis, loader(records), limit=2, keep=keep) == ["a", "c", "e"]


def test_new_top_entry_between_chunks_is_not_duplicated(redis, monkeypatch):
    monkeypatch.setattr(pagination, "CHUNK", 2)
    records = store(redis, {"a": 5, "b": 4, "c": 3, "d": 2, "e": 1})

    async def add_top(calls):
        if calls == 1:  # after the first chunk was read
            await redis.zadd(KEY, {"new": 9})
            records["new"] = Item("new")

    items, after = run(
        walk_index(redis, KEY, after=None, limit=10, load=loader(records, [], add_top))
    )

    assert ids_of(items) == ["a", "b", "c", "d", "e"]
    assert after is None


def test_removed_entry_between_chunks_does_not_skip_the_next(redis, monkeypatch):
    monkeypatch.setattr(pagination, "CHUNK", 2)
    records = store(redis, {"a": 5, "b": 4, "c": 3, "d": 2, "e": 1})

    async def remove_seen(calls):
        if calls == 1:  # after the first chunk was read
            await redis.zrem(KEY, "a")

    items, after = run(
        walk_index(redis, KEY, after=None, limit=10, load=loader(records, [], remove_seen))
    )

    assert ids_of(items) == ["a", "b", "c", "d", "e"]
    assert after is None


def test_walk_after_a_cursor_starts_past_it(redis):
    records = store(redis, {"a": 3, "b": 2, "c": 2, "d": 1})

    items, _ = run(
        walk_index(redis, KEY, after=Cursor(score=2, id="c"), limit=10, load=loader(records))
    )

    assert ids_of(items) == ["b", "d"]


def test_walk_of_a_missing_index_is_empty(redis):
    assert run(walk_index(redis, KEY, after=None, limit=5, load=loader({}))) == ([], None)


class StrPage(Page[str]):
    pass


def test_page_links_keep_the_query_and_replace_start():
    url = URL("http://test/api/v1/things?status=b&start=old&status=a&limit=5&x=1")

    page = StrPage.of(["i"], url=url, limit=5, after=Cursor(score=2, id="c"))

    assert page.first == "/api/v1/things?limit=5&status=b&status=a&x=1"
    assert page.next == f"{page.first}&start={Cursor(score=2, id='c').encode()}"
    assert page.items == ["i"]
    assert page.limit == 5


def test_page_links_name_the_limit_used_and_the_last_page_has_no_next():
    page = StrPage.of([], url=URL("http://test/api/v1/things"), limit=20, after=None)

    assert page.first == "/api/v1/things?limit=20"
    assert page.next is None
