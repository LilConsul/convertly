"""Keyset pagination over Redis ZSET indexes scored by epoch ms, and the page model.

A page is read with `walk_index` from a cursor, the ``(score, id)`` of the last item of the
page before, handed to the client as an opaque ``start`` token (`Cursor.encode`). The links of
a page (`Page.of`) are the request's own URL with only ``limit`` and ``start`` replaced, so
whatever filters the request had carry over.
"""

import base64
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self
from urllib.parse import urlencode

from pydantic import BaseModel, Field
from starlette.datastructures import QueryParams

from convertly_api.common.errors import InvalidPageTokenHttpError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from redis.asyncio import Redis
    from starlette.datastructures import URL

# How many index entries `walk_index` reads at a time.
CHUNK: Final = 100


@dataclass(frozen=True, slots=True, order=True)
class Cursor:
    """A position in an index: an entry's score (epoch ms) and id; pages start after it."""

    score: int
    id: str

    def encode(self) -> str:
        """The opaque ``start`` token: URL-safe base64 of ``<score>:<id>``, no padding."""
        raw = f"{self.score}:{self.id}".encode()
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @classmethod
    def decode(cls, token: str) -> Self:
        """The cursor in a ``start`` token.

        Raises:
            InvalidPageTokenHttpError: The token is not one `encode` made.
        """
        try:
            raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
            score, entry_id = raw.split(":", 1)
        except ValueError:  # binascii.Error and UnicodeError included
            raise InvalidPageTokenHttpError from None
        if not (score.isascii() and score.isdigit()) or not entry_id:
            raise InvalidPageTokenHttpError
        return cls(score=int(score), id=entry_id)


class PageQuery(BaseModel):
    """The page parameters of a list route; take it as ``Annotated[..., Query()]``."""

    limit: int = Field(20, ge=1, le=100, description="The most items per page.")
    start: str | None = Field(
        None, description="Where the page starts: the token in a `next` link. None: the first."
    )


class Page[T](BaseModel):
    """One page of a list, newest first, with the links to the first and the next page."""

    items: list[T] = Field(description="The items that match the filters, newest first.")
    limit: int = Field(description="The most items a page holds.", ge=1, le=100)
    first: str = Field(description="The first page, with the same filters and `limit`.")
    next: str | None = Field(
        description="The page after this one, with the same filters and `limit`; null on the last."
    )

    @classmethod
    def of(cls, items: list[T], *, url: URL, limit: int, after: Cursor | None) -> Self:
        """The page of `items` requested at `url`; `after` is the cursor of the next, if any."""
        kept = [
            (k, v) for k, v in QueryParams(url.query).multi_items() if k not in {"limit", "start"}
        ]
        first = [("limit", str(limit)), *kept]
        nxt = None if after is None else [*first, ("start", after.encode())]
        return cls(
            items=items,
            limit=limit,
            first=f"{url.path}?{urlencode(first)}",
            next=None if nxt is None else f"{url.path}?{urlencode(nxt)}",
        )


async def _chunk(redis: Redis, key: str, after: Cursor | None) -> list[Cursor]:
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


async def walk_index[T](  # noqa: PLR0913 - keyword-only: the page and how to read records
    redis: Redis,
    key: str,
    *,
    after: Cursor | None,
    limit: int,
    load: Callable[[list[str]], Awaitable[list[T | None]]],
    keep: Callable[[T], bool] | None = None,
) -> tuple[list[T], Cursor | None]:
    """One page of the ZSET `key` after `after`: score, then id, descending.

    Reads the index in chunks; `load` turns a chunk's ids into records (None for one that is
    gone), and those `keep` accepts (all, without it) are collected until one more than
    `limit` is found or the index ends. Ids whose record is gone are dropped from the index.
    Returns the page and, when another follows, the cursor after its last item.
    """
    found: list[tuple[Cursor, T]] = []
    gone: list[str] = []
    bound = after
    while len(found) <= limit:
        entries = await _chunk(redis, key, bound)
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
    page = found[:limit]
    more = len(found) > limit
    return [record for _, record in page], page[-1][0] if more else None
