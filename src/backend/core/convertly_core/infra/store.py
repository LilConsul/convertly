"""Releasing files, shared by the API and the worker.

Loading records is `convertly_core.infra.reads`. Core never depends on Redis at run time: the
caller passes its own client, so `redis` is only imported for type checking.
"""

from typing import TYPE_CHECKING

from convertly_core.infra.scripts import RELEASE_FILE, release_file_args

if TYPE_CHECKING:
    from collections.abc import Iterable

    from redis.asyncio import Redis

    from convertly_core.infra.records import FileRecord


async def release_files(redis: Redis, files: Iterable[FileRecord], *, now: int) -> None:
    """Drop the owner's reference to each file (`RELEASE_FILE`); a pinned one stays to expire."""
    for file in files:
        script_keys, argv = release_file_args(
            file.id, owner=file.owner, sha256=file.sha256, now=now
        )
        await redis.eval(RELEASE_FILE, len(script_keys), *script_keys, *argv)
