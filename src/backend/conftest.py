"""Shared pytest fixtures."""

from typing import TYPE_CHECKING

import pytest

from convertly_core import registry
from convertly_core.settings import get_app_settings

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _isolated_registry() -> Iterator[None]:
    """Restore the global converter registry after every test."""
    snapshot = dict(registry._converters)
    yield
    registry._converters.clear()
    registry._converters.update(snapshot)


@pytest.fixture(autouse=True)
def _fresh_settings() -> Iterator[None]:
    """Drop the cached settings singleton so env changes in one test never leak into another."""
    get_app_settings.cache_clear()
    yield
    get_app_settings.cache_clear()
