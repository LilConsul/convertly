"""Dependencies the routes share: Redis, the stream reader and storage.

Redis and the reader are created once in the app's lifespan (`main.lifespan`) and kept on ``app.state``; tests
replace these functions through ``app.dependency_overrides``. Settings are not a dependency:
import ``settings`` from `convertly_core.settings`.
"""

from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis

from convertly_api.events.reader import StreamReader
from convertly_core.infra.storage import LocalStorage, Storage
from convertly_core.settings import settings


def get_redis(request: Request) -> Redis:
    redis = request.app.state.redis
    if not isinstance(redis, Redis):
        raise TypeError("app.state.redis is not set up; is the lifespan running?")
    return redis


def get_reader(request: Request) -> StreamReader:
    reader = request.app.state.reader
    if not isinstance(reader, StreamReader):
        raise TypeError("app.state.reader is not set up; is the lifespan running?")
    return reader


def get_storage() -> Storage:
    return LocalStorage(settings.storage_dir)


type RedisDep = Annotated[Redis, Depends(get_redis)]
type ReaderDep = Annotated[StreamReader, Depends(get_reader)]
type StorageDep = Annotated[Storage, Depends(get_storage)]
