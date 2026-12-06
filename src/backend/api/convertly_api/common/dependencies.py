"""Dependencies the routes share: Redis, and storage.

Redis is created once in the app's lifespan (`main.lifespan`) and kept on ``app.state``; tests replace these functions through ``app.dependency_overrides``. Settings are
not a dependency: import ``settings`` from `convertly_core.settings`.
"""

from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis

from convertly_core.infra.storage import LocalStorage, Storage
from convertly_core.settings import settings


def get_redis(request: Request) -> Redis:
    redis = request.app.state.redis
    if not isinstance(redis, Redis):
        raise TypeError("app.state.redis is not set up; is the lifespan running?")
    return redis


def get_storage() -> Storage:
    return LocalStorage(settings.storage_dir)


type RedisDep = Annotated[Redis, Depends(get_redis)]
type StorageDep = Annotated[Storage, Depends(get_storage)]
