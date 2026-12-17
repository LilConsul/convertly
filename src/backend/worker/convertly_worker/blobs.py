"""Keeping a file the worker made (a result, a zip entry) as a blob, around the Redis function that takes it."""

import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from convertly_core.infra.storage import Storage


async def keep_blob[T](
    storage: Storage,
    staged: Path,
    sha256: str,
    take: Callable[[], Awaitable[T]],
    *,
    taken: Callable[[T], bool],
) -> T:
    """Save `staged` as blob `sha256`, run `take` (the Redis function taking its reference), and finish.

    A blob already stored keeps `staged` until the reference is taken: the scheduler may have
    deleted that orphan blob meanwhile, so `Storage.finish_save` puts the bytes back. When `take`
    raised, it may have taken the reference all the same: the bytes are kept too
    (reconciliation removes a blob nothing references). Only an answer `taken` says no to
    discards them. Returns what `take` returned.
    """
    await asyncio.to_thread(storage.save_file, staged, sha256)
    try:
        result = await take()
    except BaseException:
        await asyncio.to_thread(storage.finish_save, staged, sha256)
        raise
    if taken(result):
        await asyncio.to_thread(storage.finish_save, staged, sha256)
    else:
        await asyncio.to_thread(staged.unlink, missing_ok=True)
    return result
