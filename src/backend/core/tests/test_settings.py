from pathlib import Path

import pytest
from pydantic import ValidationError

from convertly_core import settings as settings_module
from convertly_core.settings import ENV_FILE, PROJECT_ROOT, Settings, get_settings


def test_project_root_is_repo_root():
    assert (PROJECT_ROOT / "docker-compose.yml").is_file()
    assert ENV_FILE == PROJECT_ROOT / ".env"


def test_get_settings_is_cached_singleton():
    assert get_settings() is get_settings()


def test_cache_clear_rebuilds(monkeypatch):
    first = get_settings()
    monkeypatch.setenv("LOG_LEVEL", "debug")
    assert get_settings() is first  # cached: env change not seen yet
    get_settings.cache_clear()
    assert get_settings().log_level == "DEBUG"


def test_env_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("REDIS_URL", "redis://example:6379/1")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("MAX_UPLOAD_SIZE", "42")
    monkeypatch.setenv("FILE_TTL_SECONDS", "7")
    monkeypatch.setenv("CORS_ORIGINS", "http://a, http://b,")
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "172.30.0.0/24, 10.0.0.1")
    s = Settings(_env_file=None)
    assert s.redis_url == "redis://example:6379/1"
    assert s.storage_dir == tmp_path
    assert s.max_upload_size == 42
    assert s.file_ttl_seconds == 7
    assert s.cors_origins == ["http://a", "http://b"]
    assert s.forwarded_allow_ips == ["172.30.0.0/24", "10.0.0.1"]


def test_reads_env_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("LOG_LEVEL=warning\nVITE_API_URL=ignored\n", encoding="utf-8")
    assert Settings(_env_file=env).log_level == "WARNING"


def test_env_example_is_valid():
    example = PROJECT_ROOT / ".env.example"
    s = Settings(_env_file=example)
    assert s.max_upload_size > 0
    assert s.cors_origins


@pytest.mark.parametrize(("name", "value"), [("LOG_LEVEL", "LOUD"), ("MAX_UPLOAD_SIZE", "0")])
def test_invalid_values_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_default_storage_dir_under_backend():
    assert Settings(_env_file=None).storage_dir == settings_module.BACKEND_ROOT / "storage"
    assert isinstance(settings_module.BACKEND_ROOT, Path)


def test_module_level_settings_instance():
    assert isinstance(settings_module.settings, Settings)
