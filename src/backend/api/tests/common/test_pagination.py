import asyncio
import base64

import pytest
from fastapi import HTTPException
from starlette.datastructures import URL

from convertly_api.common import pagination
from convertly_api.common.errors import InvalidPageTokenHttpError
from convertly_api.common.pagination import (
    Cursor,
    Page,
    PageStart,
    Window,
    walk_index,
    window_of,
)

KEY = "index"


def run(coro):
    return asyncio.run(coro)


def _b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


@pytest.mark.parametrize("before", [False, True])
def test_start_round_trips(before):
    start = PageStart(Cursor(score=1_796_900_000_000, id="c1"), before=before)

    assert PageStart.decode(start.encode()) == start


def test_next_token_format_is_unchanged():
    """``<score>:<id>`` in URL-safe base64 without padding, as the tokens already handed out."""
    assert PageStart(Cursor(score=1_796_900_000_000, id="c1")).encode() == "MTc5NjkwMDAwMDAwMDpjMQ"


def test_prev_token_marks_its_direction():
    assert PageStart(Cursor(score=12, id="c1"), before=True).encode() == _b64("~12:c1")


@pytest.mark.parametrize(
    "token",
    ["!!!", _b64("no-colon"), _b64("soon:c1"), _b64("12:"), "é", _b64("-1:c1"), _b64("~~1:c1")],
)
def test_malformed_token_is_an_invalid_start(token):
    with pytest.raises(InvalidPageTokenHttpError) as caught:
        PageStart.decode(token)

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
    seen, start = [], None
    while True:
        window = run(walk_index(redis, KEY, start=start, limit=limit, load=load, keep=keep))
        seen += ids_of(window.items)
        if window.next is None:
            return seen
        start = window.next


def test_walk_orders_by_score_then_id_descending(redis):
    records = store(redis, {"b": 2, "a": 2, "c": 1, "d": 3})

    w = run(walk_index(redis, KEY, start=None, limit=10, load=loader(records)))

    assert ids_of(w.items) == ["d", "b", "a", "c"]
    assert w.next is None


def test_walk_returns_the_cursor_after_the_last_item_when_more_follow(redis):
    records = store(redis, {"a": 3, "b": 2, "c": 1})

    w = run(walk_index(redis, KEY, start=None, limit=2, load=loader(records)))

    assert ids_of(w.items) == ["a", "b"]
    assert w.next == PageStart(Cursor(score=2, id="b"))


def test_walk_last_page_exactly_full_has_no_next(redis):
    records = store(redis, {"a": 2, "b": 1})

    w = run(walk_index(redis, KEY, start=None, limit=2, load=loader(records)))

    assert ids_of(w.items) == ["a", "b"]
    assert w.next is None


@pytest.mark.parametrize("chunk", [1, 2, 3, 100])
def test_ties_in_one_score_split_across_pages(redis, monkeypatch, chunk):
    monkeypatch.setattr(pagination, "CHUNK", chunk)
    records = store(redis, {f"s{n}": 5 for n in range(7)} | {"older": 4, "newer": 6})

    seen = walk_all(redis, loader(records), limit=3)

    assert seen == ["newer", *(f"s{n}" for n in range(6, -1, -1)), "older"]


def test_gone_ids_are_skipped_and_removed(redis, monkeypatch):
    monkeypatch.setattr(pagination, "CHUNK", 2)
    records = store(redis, {"a": 5, "gone1": 4, "b": 3, "gone2": 2, "c": 1})

    w = run(walk_index(redis, KEY, start=None, limit=3, load=loader(records)))

    assert ids_of(w.items) == ["a", "b", "c"]
    assert w.next is None
    assert run(redis.zrange(KEY, 0, -1)) == ["c", "b", "a"]


def test_keep_filters_and_the_page_fills_past_skipped_records(redis, monkeypatch):
    monkeypatch.setattr(pagination, "CHUNK", 2)
    kinds = {"a": "x", "b": "y", "c": "x", "d": "y", "e": "x"}
    records = store(redis, {"a": 5, "b": 4, "c": 3, "d": 2, "e": 1}, kinds=kinds)

    def keep(item):
        return item.kind == "x"

    w = run(walk_index(redis, KEY, start=None, limit=2, load=loader(records), keep=keep))

    assert ids_of(w.items) == ["a", "c"]
    assert w.next == PageStart(Cursor(score=3, id="c"))
    assert walk_all(redis, loader(records), limit=2, keep=keep) == ["a", "c", "e"]


def test_new_top_entry_between_chunks_is_not_duplicated(redis, monkeypatch):
    monkeypatch.setattr(pagination, "CHUNK", 2)
    records = store(redis, {"a": 5, "b": 4, "c": 3, "d": 2, "e": 1})

    async def add_top(calls):
        if calls == 1:  # after the first chunk was read
            await redis.zadd(KEY, {"new": 9})
            records["new"] = Item("new")

    w = run(walk_index(redis, KEY, start=None, limit=10, load=loader(records, [], add_top)))

    assert ids_of(w.items) == ["a", "b", "c", "d", "e"]
    assert w.next is None


def test_removed_entry_between_chunks_does_not_skip_the_next(redis, monkeypatch):
    monkeypatch.setattr(pagination, "CHUNK", 2)
    records = store(redis, {"a": 5, "b": 4, "c": 3, "d": 2, "e": 1})

    async def remove_seen(calls):
        if calls == 1:  # after the first chunk was read
            await redis.zrem(KEY, "a")

    w = run(walk_index(redis, KEY, start=None, limit=10, load=loader(records, [], remove_seen)))

    assert ids_of(w.items) == ["a", "b", "c", "d", "e"]
    assert w.next is None


def test_walk_after_a_cursor_starts_past_it(redis):
    records = store(redis, {"a": 3, "b": 2, "c": 2, "d": 1})

    w = run(
        walk_index(
            redis, KEY, start=PageStart(Cursor(score=2, id="c")), limit=10, load=loader(records)
        )
    )

    assert ids_of(w.items) == ["b", "d"]


def test_walk_of_a_missing_index_is_empty(redis):
    assert run(walk_index(redis, KEY, start=None, limit=5, load=loader({}))) == Window(
        [], None, None
    )


class StrPage(Page[str]):
    pass


def test_page_links_keep_the_query_and_replace_start():
    url = URL("http://test/api/v1/things?status=b&start=old&status=a&limit=5&x=1")

    nxt = PageStart(Cursor(score=2, id="c"))
    prev = PageStart(Cursor(score=4, id="a"), before=True)

    page = StrPage.of(["i"], url=url, limit=5, next_start=nxt, prev_start=prev)

    assert page.first == "/api/v1/things?limit=5&status=b&status=a&x=1"
    assert page.next == f"{page.first}&start={nxt.encode()}"
    assert page.prev == f"{page.first}&start={prev.encode()}"
    assert page.items == ["i"]
    assert page.limit == 5


def test_page_links_name_the_limit_used_and_the_last_page_has_no_next():
    page = StrPage.of(
        [], url=URL("http://test/api/v1/things"), limit=20, next_start=None, prev_start=None
    )

    assert page.first == "/api/v1/things?limit=20"
    assert page.next is None
    assert page.prev is None


def pages_back(redis, load, start, *, limit, keep=None):
    """The pages from `start` following `prev`, each page's ids, until the first page."""
    pages = []
    while start is not None:
        window = run(walk_index(redis, KEY, start=start, limit=limit, load=load, keep=keep))
        pages.append(ids_of(window.items))
        start = window.prev
    return pages


def test_first_page_has_no_prev_and_a_later_page_has_one(redis):
    records = store(redis, {"a": 5, "b": 4, "c": 3, "d": 2, "e": 1})

    first = run(walk_index(redis, KEY, start=None, limit=2, load=loader(records)))
    second = run(walk_index(redis, KEY, start=first.next, limit=2, load=loader(records)))

    assert first.prev is None
    assert ids_of(second.items) == ["c", "d"]
    assert second.prev == PageStart(Cursor(score=3, id="c"), before=True)


def test_prev_returns_the_page_before(redis):
    records = store(redis, {n: 10 - i for i, n in enumerate("abcdefg")})
    load = loader(records)
    p1 = run(walk_index(redis, KEY, start=None, limit=2, load=load))
    p2 = run(walk_index(redis, KEY, start=p1.next, limit=2, load=load))
    p3 = run(walk_index(redis, KEY, start=p2.next, limit=2, load=load))

    back = run(walk_index(redis, KEY, start=p3.prev, limit=2, load=load))

    assert ids_of(p3.items) == ["e", "f"]
    assert ids_of(back.items) == ["c", "d"]
    assert back.next == p2.next
    assert back.prev is not None


def test_prev_that_reaches_the_top_is_a_short_page_without_prev(redis):
    records = store(redis, {n: 10 - i for i, n in enumerate("abcde")})
    load = loader(records)
    # A page that starts one item down: going back finds only "a" before it.
    later = run(
        walk_index(redis, KEY, start=PageStart(Cursor(score=10, id="a")), limit=2, load=load)
    )

    back = run(walk_index(redis, KEY, start=later.prev, limit=2, load=load))

    assert ids_of(back.items) == ["a"]
    assert back.prev is None
    assert back.next == PageStart(Cursor(score=10, id="a"))


def test_prev_after_new_items_arrive_repeats_nothing(redis):
    records = store(redis, {n: 10 - i for i, n in enumerate("abcdef")})
    load = loader(records)
    p1 = run(walk_index(redis, KEY, start=None, limit=3, load=load))
    p2 = run(walk_index(redis, KEY, start=p1.next, limit=3, load=load))
    records |= store(redis, {"n1": 11, "n2": 12})

    back = run(walk_index(redis, KEY, start=p2.prev, limit=3, load=load))
    top = run(walk_index(redis, KEY, start=back.prev, limit=3, load=load))

    assert ids_of(back.items) == ["a", "b", "c"]
    assert ids_of(top.items) == ["n2", "n1"]
    assert top.prev is None


def test_prev_that_finds_nothing_is_the_first_page(redis):
    records = store(redis, {n: 10 - i for i, n in enumerate("abc")})

    back = run(
        walk_index(
            redis,
            KEY,
            start=PageStart(Cursor(score=10, id="a"), before=True),
            limit=2,
            load=loader(records),
        )
    )

    assert ids_of(back.items) == ["a", "b"]
    assert back.prev is None


def test_empty_page_after_its_items_are_gone_links_back(redis):
    records = store(redis, {n: 10 - i for i, n in enumerate("abcd")})
    load = loader(records)
    p1 = run(walk_index(redis, KEY, start=None, limit=2, load=load))
    run(redis.zrem(KEY, "c", "d"))

    p2 = run(walk_index(redis, KEY, start=p1.next, limit=2, load=load))
    back = run(walk_index(redis, KEY, start=p2.prev, limit=2, load=load))

    assert p2.items == []
    assert p2.next is None
    assert p2.prev == PageStart(Cursor(score=9, id="b"), before=True)
    assert ids_of(back.items) == ["a"]


def test_window_of_pages_a_list_in_memory_like_walk_index(redis):
    entries = {n: 10 - i for i, n in enumerate("abcde")}
    records = store(redis, entries)
    in_memory = [(Cursor(score=score, id=i), records[i]) for i, score in entries.items()]

    def both(start):
        walked = run(walk_index(redis, KEY, start=start, limit=2, load=loader(records)))
        return walked, window_of(in_memory, start=start, limit=2)

    start = None
    while True:
        walked, listed = both(start)
        assert listed == walked
        back_walked, back_listed = both(walked.prev) if walked.prev else (None, None)
        assert back_listed == back_walked
        if walked.next is None:
            break
        start = walked.next


@pytest.mark.parametrize("chunk", [1, 2, 100])
def test_walking_back_mirrors_walking_forward(redis, monkeypatch, chunk):
    monkeypatch.setattr(pagination, "CHUNK", chunk)
    kinds = {f"s{n}": ("x" if n % 3 else "y") for n in range(9)}
    entries = {f"s{n}": 5 for n in range(5)} | {f"s{n}": n for n in range(5, 9)}
    records = store(redis, entries, kinds=kinds)
    load = loader(records)

    def keep(item):
        return item.kind == "x"

    forward, start = [], None
    while True:
        window = run(walk_index(redis, KEY, start=start, limit=2, load=load, keep=keep))
        forward.append(ids_of(window.items))
        if window.next is None:
            break
        start = window.next
    last = run(walk_index(redis, KEY, start=start, limit=2, load=load, keep=keep))

    assert pages_back(redis, load, last.prev, limit=2, keep=keep) == forward[-2::-1]
