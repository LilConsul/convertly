"""Fixtures for scheduler tests: fake Redis (with Lua) and fast timings."""

import fakeredis
import pytest

from convertly_core.settings import Settings


@pytest.fixture
def settings():
    """Tiny tick and lock so loop tests finish in well under a second."""
    return Settings(_env_file=None, scheduler_tick_seconds=0.02, scheduler_lock_seconds=0.2)


@pytest.fixture
def redis():
    return fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
