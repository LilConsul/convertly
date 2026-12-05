"""Dependencies the routes share: Redis, storage and the queue broker.

Redis and the broker are created once in the app's lifespan (`main.lifespan`) and kept on
``app.state``; tests replace these functions through ``app.dependency_overrides``. Settings are
not a dependency: import ``settings`` from `convertly_core.settings`.
"""

from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from taskiq import AsyncBroker

from convertly_core.infra.storage import LocalStorage, Storage
from convertly_core.settings import settings


def get_redis(request: Request) -> Redis:
    redis = request.app.state.redis
    if not isinstance(redis, Redis):
        raise TypeError("app.state.redis is not set up; is the lifespan running?")
    return redis


def get_broker(request: Request) -> AsyncBroker:
    broker = request.app.state.broker
    if not isinstance(broker, AsyncBroker):
        raise TypeError("app.state.broker is not set up; is the lifespan running?")
    return broker


def get_storage() -> Storage:
    return LocalStorage(settings.storage_dir)


type RedisDep = Annotated[Redis, Depends(get_redis)]
type BrokerDep = Annotated[AsyncBroker, Depends(get_broker)]
type StorageDep = Annotated[Storage, Depends(get_storage)]
