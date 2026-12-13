"""Fixtures for the integration tests, also imported by `api/tests/conftest.py`."""

import os
import sys
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from convertly_core.settings import Settings, get_app_settings

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

# convertly_worker.app builds its broker on import and has no default queue.
os.environ.setdefault("WORKER_QUEUE", "fast")


def browser_client() -> TestClient:
    """A `TestClient` on the API app that sends the CSRF header, as the frontend does."""
    from convertly_api.main import app

    return TestClient(app, headers={"X-Requested-With": "test"})


@pytest.fixture(autouse=True)
def _fresh_settings() -> Iterator[None]:
    """Drop the cached settings singleton so env changes in one test never leak into another."""
    get_app_settings.cache_clear()
    yield
    get_app_settings.cache_clear()


@pytest.fixture
def use_settings(monkeypatch: pytest.MonkeyPatch) -> Callable[[Settings], None]:
    """Swap the ``settings`` singleton for a test.

    Modules import it with ``from convertly_core.settings import settings``, so every loaded
    convertly module holding it gets the replacement; monkeypatch restores them afterwards.
    """

    def install(replacement: Settings) -> None:
        for name, module in list(sys.modules.items()):
            if name.startswith("convertly_") and isinstance(
                getattr(module, "settings", None), Settings
            ):
                monkeypatch.setattr(module, "settings", replacement)

    return install
