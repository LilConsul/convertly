import os

import pytest


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path, monkeypatch):
    """Run every core test in an empty cwd, with no CONVERTLY_* env and fresh caches."""
    from convertly_core import requirements
    from convertly_core.settings import get_settings

    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("CONVERTLY_"):
            monkeypatch.delenv(key)
    get_settings.cache_clear()
    requirements.clear_cache()
    yield
    get_settings.cache_clear()
    requirements.clear_cache()
