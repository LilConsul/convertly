"""Shared pytest fixtures."""

from typing import TYPE_CHECKING

import pytest

from convertly_core.settings import get_app_settings

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _fresh_settings() -> Iterator[None]:
    """Drop the cached settings singleton so env changes in one test never leak into another."""
    get_app_settings.cache_clear()
    yield
    get_app_settings.cache_clear()
