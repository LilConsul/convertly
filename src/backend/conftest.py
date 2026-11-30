"""Shared pytest fixtures."""

from typing import TYPE_CHECKING

import pytest

from convertly_core import registry

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _isolated_registry() -> Iterator[None]:
    """Restore the global converter registry after every test."""
    snapshot = dict(registry._converters)
    yield
    registry._converters.clear()
    registry._converters.update(snapshot)
