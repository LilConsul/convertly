"""Keyset pagination over Redis ZSET indexes scored by epoch ms, and the page model.

A page is read with `walk_index` from a `PageStart`: a cursor, the ``(score, id)`` of an item
of a neighbouring page, and whether the page lies after it (the page a `next` link names) or
before it (the page a `prev` link names). The client gets it as an opaque ``start`` token
(`PageStart.encode`). The links of a page (`Page.of`) are the request's own URL with only
``limit`` and ``start`` replaced, so whatever filters the request had carry over.
"""

import base64
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self
from urllib.parse import urlencode

from pydantic import BaseModel, Field
from starlette.datastructures import QueryParams

from convertly_api.common.errors import InvalidPageTokenHttpError
from convertly_api.common.urls import API_V1

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from redis.asyncio import Redis
    from starlette.datastructures import URL

# How many index entries `walk_index` reads at a time.
CHUNK: Final = 100
# Marks a token for the page before its cursor; a token without it names the page after.
_BEFORE: Final = "~"


@dataclass(frozen=True, slots=True)
class Cursor:
    """A position in an index: an entry's score (epoch ms) and id."""

    score: int
    id: str


@dataclass(frozen=True, slots=True)
class PageStart:
    """Where a page starts: right after `cursor` (newer to older), or right before it."""

    cursor: Cursor
    before: bool = False

    def encode(self) -> str:
        """The opaque ``start`` token: URL-safe base64 of ``[~]<score>:<id>``, no padding."""
        raw = f"{_BEFORE if self.before else ''}{self.cursor.score}:{self.cursor.id}".encode()
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @classmethod
    def decode(cls, token: str) -> Self:
        """The start in a ``start`` token.

        Raises:
            InvalidPageTokenHttpError: The token is not one `encode` made.
        """
        try:
            raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
            score, entry_id = raw.removeprefix(_BEFORE).split(":", 1)
        except ValueError:  # binascii.Error and UnicodeError included
            raise InvalidPageTokenHttpError from None
        if not (score.isascii() and score.isdigit()) or not entry_id:
            raise InvalidPageTokenHttpError
        return cls(Cursor(score=int(score), id=entry_id), before=raw.startswith(_BEFORE))


@dataclass(frozen=True, slots=True)
class Window[T]:
    """One page read by `walk_index`, newest first, and where its neighbours start."""

    items: list[T]
    next: PageStart | None
    prev: PageStart | None


class PageQuery(BaseModel):
    """The page parameters of a list route; take it as ``Annotated[..., Query()]``."""

    limit: int = Field(20, ge=1, le=100, description="The most items per page.")
    start: str | None = Field(
        None,
        description="Where the page starts: the token in a `next` or `prev` link. None: the first.",
    )


class Page[T](BaseModel):
    """One page of a list, newest first, with the links to the first, next and previous page."""

    items: list[T] = Field(description="The items that match the filters, newest first.")
    limit: int = Field(description="The most items a page holds.", ge=1, le=100, examples=[20])
    first: str = Field(
        description="The first page, with the same filters and `limit`.",
        examples=[f"{API_V1}/files?limit=20"],
    )
    next: str | None = Field(
        description="The page after this one, with the same filters and `limit`; null on the last.",
        examples=[f"{API_V1}/files?limit=20&start=MTc5NjkwMDAwMDAwMDozZjJi"],
    )
    prev: str | None = Field(
        description=(
            "The page before this one, with the same filters and `limit`; null at the top of "
            "the list. A page reached through `prev` may be short when it is the top."
        ),
        examples=[None],
    )

    @classmethod
    def of(
        cls,
        items: list[T],
        *,
        url: URL,
        limit: int,
        next_start: PageStart | None,
        prev_start: PageStart | None,
    ) -> Self:
        """The page of `items` requested at `url`, linking where its neighbours start."""
        kept = [
            (k, v) for k, v in QueryParams(url.query).multi_items() if k not in {"limit", "start"}
        ]
        first = [("limit", str(limit)), *kept]

        def link(start: PageStart | None) -> str | None:
            if start is None:
                return None
            return f"{url.path}?{urlencode([*first, ('start', start.encode())])}"

        return cls(
            items=items,
            limit=limit,
            first=f"{url.path}?{urlencode(first)}",
            next=link(next_start),
            prev=link(prev_start),
        )


async def _chunk_after(redis: Redis, key: str, after: Cursor | None) -> list[Cursor]:
    """Up to `CHUNK` entries after `after` in descending ``(score, id)`` order.

    The bound is exclusive and by value, not an offset, so entries added or removed meanwhile
    never shift it. Entries tied with `after` on its score come first; there are few, as the
    score is a millisecond.
    """
    if after is None:
        rows = await redis.zrevrangebyscore(
            key, "+inf", "-inf", start=0, num=CHUNK, withscores=True
        )
        return [Cursor(score=int(score), id=str(member)) for member, score in rows]
    async with redis.pipeline(transaction=False) as pipe:
        pipe.zrevrangebyscore(key, after.score, after.score)
        pipe.zrevrangebyscore(key, f"({after.score}", "-inf", start=0, num=CHUNK, withscores=True)
        ties, rows = await pipe.execute()
    tied = [Cursor(score=after.score, id=str(m)) for m in ties if str(m) < after.id]
    return tied + [Cursor(score=int(score), id=str(member)) for member, score in rows]


async def _chunk_before(redis: Redis, key: str, before: Cursor) -> list[Cursor]:
    """Up to `CHUNK` entries before `before` in ascending ``(score, id)`` order (toward newer).

    The mirror of `_chunk_after`: exclusive, by value, ties with `before` first.
    """
    async with redis.pipeline(transaction=False) as pipe:
        pipe.zrangebyscore(key, before.score, before.score)
        pipe.zrangebyscore(key, f"({before.score}", "+inf", start=0, num=CHUNK, withscores=True)
        ties, rows = await pipe.execute()
    tied = [Cursor(score=before.score, id=str(m)) for m in ties if str(m) > before.id]
    return tied + [Cursor(score=int(score), id=str(member)) for member, score in rows]


async def _collect[T](  # noqa: PLR0913 - the walk's bound and how to read records
    redis: Redis,
    key: str,
    *,
    start: PageStart | None,
    limit: int,
    load: Callable[[list[str]], Awaitable[list[T | None]]],
    keep: Callable[[T], bool] | None,
) -> list[tuple[Cursor, T]]:
    """Up to ``limit + 1`` kept records from `start` on, in walking order; drops gone ids."""
    found: list[tuple[Cursor, T]] = []
    gone: list[str] = []
    bound = None if start is None else start.cursor
    while len(found) <= limit:
        if start is not None and start.before:
            assert bound is not None  # noqa: S101 - a backward walk always has a cursor
            entries = await _chunk_before(redis, key, bound)
        else:
            entries = await _chunk_after(redis, key, bound)
        if not entries:
            break
        bound = entries[-1]
        records = await load([entry.id for entry in entries])
        for entry, record in zip(entries, records, strict=True):
            if record is None:
                gone.append(entry.id)
            elif keep is None or keep(record):
                found.append((entry, record))
    if gone:
        await redis.zrem(key, *gone)
    return found


def _window[T](
    found: list[tuple[Cursor, T]], start: PageStart | None, limit: int
) -> Window[T] | None:
    """The page of up to ``limit + 1`` records `found` in walking order from `start`.

    None for a page before a cursor that finds nothing: nothing is newer than the cursor, so
    the page before it is the first page.
    """
    more = len(found) > limit
    page = found[:limit]
    if start is not None and start.before:
        if not page:
            return None
        page.reverse()
        return Window(
            items=[record for _, record in page],
            next=PageStart(page[-1][0]),
            prev=PageStart(page[0][0], before=True) if more else None,
        )
    if start is None:
        prev = None
    elif page:
        prev = PageStart(page[0][0], before=True)
    else:
        # Everything after the cursor is gone: go back from the cursor itself.
        prev = PageStart(start.cursor, before=True)
    return Window(
        items=[record for _, record in page],
        next=PageStart(page[-1][0]) if more else None,
        prev=prev,
    )


def window_of[T](
    entries: list[tuple[Cursor, T]], *, start: PageStart | None, limit: int
) -> Window[T]:
    """One page of `entries` (newest first) from `start`, like `walk_index` over a ZSET.

    For a list already in memory, e.g. records looked up by id rather than walked.
    """
    if start is None:
        found = entries[: limit + 1]
    elif start.before:
        bound = (start.cursor.score, start.cursor.id)
        found = [e for e in reversed(entries) if (e[0].score, e[0].id) > bound][: limit + 1]
    else:
        bound = (start.cursor.score, start.cursor.id)
        found = [e for e in entries if (e[0].score, e[0].id) < bound][: limit + 1]
    window = _window(found, start, limit)
    return window if window is not None else window_of(entries, start=None, limit=limit)


async def walk_index[T](  # noqa: PLR0913 - keyword-only: the page and how to read records
    redis: Redis,
    key: str,
    *,
    start: PageStart | None,
    limit: int,
    load: Callable[[list[str]], Awaitable[list[T | None]]],
    keep: Callable[[T], bool] | None = None,
) -> Window[T]:
    """One page of the ZSET `key` from `start`, newest first (score, then id, descending).

    Reads the index in chunks; `load` turns a chunk's ids into records (None for one that is
    gone), and those `keep` accepts (all, without it) are collected until one more than
    `limit` is found or the index ends.

    A read that writes: ids whose record is gone are dropped from the index (``ZREM``), so
    later pages skip them. The scheduler's sweep releases expired files anyway; this only
    tidies ids whose hash vanished between the two.

    A page before a cursor that reaches the top of the list may be short, and has no `prev`:
    it is the top. Filling it from the first page instead would repeat items when the list
    changed meanwhile. One that finds nothing at all is the first page. A page after a
    cursor whose items are all gone is empty, with a `prev` from the cursor, so the client is
    never stuck on it.
    """
    found = await _collect(redis, key, start=start, limit=limit, load=load, keep=keep)
    window = _window(found, start, limit)
    if window is None:
        return await walk_index(redis, key, start=None, limit=limit, load=load, keep=keep)
    return window
