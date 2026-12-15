"""Fixtures for scheduler tests: fake Redis (with Lua) and fast timings."""

import fakeredis
import pytest

from convertly_core.settings import Settings
from integration_tests.conftest import use_settings  # noqa: F401 - shared fixture


@pytest.fixture
def settings():
    """A tiny tick so loops move fast, and a lock TTL long enough to survive a loaded CI box."""
    return Settings(_env_file=None, scheduler_tick_seconds=0.02, scheduler_lock_seconds=1)


@pytest.fixture
def redis():
    return fakeredis.FakeAsyncRedis(server=fakeredis.FakeServer(), decode_responses=True)
