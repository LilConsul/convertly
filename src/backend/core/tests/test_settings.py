import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from convertly_core.core_settings import CoreSettings, get_settings
from convertly_core.settings import DEV_SESSION_SECRET, Settings


def test_defaults():
    s = get_settings()
    assert s.max_input_size == 200_000_000
    assert s.max_image_pixels == 100_000_000
    assert s.temp_dir == Path(tempfile.gettempdir())


def test_get_settings_is_cached():
    assert get_settings() is get_settings()


def test_toml_file_in_cwd(tmp_path):
    (tmp_path / "convertly.toml").write_text("max_image_pixels = 7\n")
    assert CoreSettings().max_image_pixels == 7


def test_env_beats_toml(tmp_path, monkeypatch):
    (tmp_path / "convertly.toml").write_text("max_image_pixels = 7\n")
    monkeypatch.setenv("CONVERTLY_MAX_IMAGE_PIXELS", "9")
    assert CoreSettings().max_image_pixels == 9


def test_init_beats_env(monkeypatch):
    monkeypatch.setenv("CONVERTLY_MAX_IMAGE_PIXELS", "9")
    assert CoreSettings(max_image_pixels=3).max_image_pixels == 3


def test_env_parses_byte_size(monkeypatch):
    monkeypatch.setenv("CONVERTLY_MAX_INPUT_SIZE", "1KB")
    assert CoreSettings().max_input_size == 1000


def test_tool_timeout_default_and_env(monkeypatch):
    assert get_settings().tool_timeout_seconds == 300
    monkeypatch.setenv("CONVERTLY_TOOL_TIMEOUT_SECONDS", "5")
    assert CoreSettings().tool_timeout_seconds == 5


def test_tool_timeout_must_be_positive():
    with pytest.raises(ValidationError):
        CoreSettings(tool_timeout_seconds=0)


def test_service_defaults():
    s = Settings(_env_file=None)
    assert s.file_ttl_seconds == 86_400
    assert s.max_upload_size == 200_000_000
    assert s.max_upload_size == s.core.max_input_size


def test_service_settings_compose_core(monkeypatch):
    monkeypatch.setenv("CONVERTLY_TOOL_TIMEOUT_SECONDS", "7")
    s = Settings(_env_file=None)
    assert isinstance(s.core, CoreSettings)
    assert s.core.tool_timeout_seconds == 7


def test_service_core_is_the_engine_settings():
    assert Settings(_env_file=None).core is get_settings()


def test_upload_limit_cannot_exceed_input_limit():
    core = CoreSettings(max_input_size=1000)
    with pytest.raises(ValidationError, match="max_upload_size"):
        Settings(_env_file=None, max_upload_size=2000, core=core)
    assert Settings(_env_file=None, max_upload_size=1000, core=core).max_upload_size == 1000


def test_session_settings_defaults():
    s = Settings(_env_file=None)
    assert s.session_secret.get_secret_value() == DEV_SESSION_SECRET
    assert s.uses_dev_session_secret
    assert s.cookie_secure is True
    assert s.session_ttl_seconds == 7 * 24 * 60 * 60


def test_session_secret_from_env(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "x" * 40)
    monkeypatch.setenv("COOKIE_SECURE", "false")
    s = Settings(_env_file=None)
    assert s.session_secret.get_secret_value() == "x" * 40
    assert not s.uses_dev_session_secret
    assert s.cookie_secure is False


def test_session_secret_must_be_long_enough():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, session_secret="short")


def test_job_secret_key_must_differ_from_session_secret():
    secret = "x" * 40
    with pytest.raises(ValidationError, match="JOB_SECRET_KEY must differ"):
        Settings(_env_file=None, session_secret=secret, job_secret_key=secret)


def test_worker_settings_defaults():
    s = Settings(_env_file=None)
    assert s.worker_concurrency == 2
    assert s.worker_heartbeat_seconds == 10


def test_cancel_poll_default_and_env(monkeypatch):
    assert Settings(_env_file=None).cancel_poll_seconds == 1
    monkeypatch.setenv("CANCEL_POLL_SECONDS", "0.5")
    assert Settings(_env_file=None).cancel_poll_seconds == 0.5


def test_cancel_poll_must_be_positive():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, cancel_poll_seconds=0)


def test_redis_timeout_and_queue_maxlen_defaults():
    s = Settings(_env_file=None)
    assert s.redis_timeout_seconds == 5
    assert s.queue_maxlen == 10_000


def test_redis_timeout_must_be_positive():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, redis_timeout_seconds=0)


def test_queue_maxlen_must_be_positive():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, queue_maxlen=0)


def test_scheduler_defaults_keep_the_lock_alive_between_ticks():
    s = Settings(_env_file=None)
    assert (s.scheduler_tick_seconds, s.scheduler_lock_seconds) == (1, 15)


@pytest.mark.parametrize(("tick", "lock"), [(1, 1), (1, 2.9), (5, 10)])
def test_scheduler_lock_must_be_at_least_three_ticks(tick, lock):
    with pytest.raises(ValidationError, match="scheduler_lock_seconds"):
        Settings(_env_file=None, scheduler_tick_seconds=tick, scheduler_lock_seconds=lock)


def test_scheduler_lock_of_exactly_three_ticks_is_valid():
    Settings(_env_file=None, scheduler_tick_seconds=1, scheduler_lock_seconds=3)


def test_scheduler_lock_must_be_at_least_a_millisecond():
    with pytest.raises(ValidationError, match="scheduler_lock_seconds"):
        Settings(_env_file=None, scheduler_tick_seconds=0.0001, scheduler_lock_seconds=0.0005)


def test_cleanup_defaults():
    s = Settings(_env_file=None)
    assert (s.reconcile_interval_seconds, s.blob_grace_seconds) == (3600, 300)


def test_reconcile_interval_must_be_positive():
    with pytest.raises(ValidationError, match="reconcile_interval_seconds"):
        Settings(_env_file=None, reconcile_interval_seconds=0)


def test_blob_grace_must_be_positive():
    with pytest.raises(ValidationError, match="blob_grace_seconds"):
        Settings(_env_file=None, blob_grace_seconds=0)


def test_engine_does_not_load_service_settings():
    """Importing the engine never builds the service settings (that reads and validates .env)."""
    code = (
        "import sys, convertly_core, convertly_core.engine.conversion; "
        "assert 'convertly_core.settings' not in sys.modules, 'service settings loaded'"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_timeout_shorter_than_media_timeout_rejected():
    core = CoreSettings(media_timeout_seconds=600)
    with pytest.raises(ValidationError) as err:
        Settings(_env_file=None, conversion_timeout_seconds=500, core=core)
    assert "conversion_timeout_seconds (500.0)" in str(err.value)
    assert "CONVERTLY_MEDIA_TIMEOUT_SECONDS (600.0)" in str(err.value)
    assert Settings(_env_file=None, conversion_timeout_seconds=600, core=core)


@pytest.mark.parametrize("name", ["MAX_MEDIA_SECONDS", "MEDIA_TIMEOUT_SECONDS"])
def test_media_limits_must_be_positive(monkeypatch, name):
    monkeypatch.setenv(f"CONVERTLY_{name}", "0")
    with pytest.raises(ValidationError):
        CoreSettings()


def test_timeout_shorter_than_tool_timeout_rejected():
    core = CoreSettings(tool_timeout_seconds=300, media_timeout_seconds=300)
    with pytest.raises(ValidationError, match="conversion_timeout_seconds"):
        Settings(_env_file=None, conversion_timeout_seconds=10, core=core)
    assert Settings(_env_file=None, conversion_timeout_seconds=300, core=core)


def test_conversion_timeout_default():
    assert Settings(_env_file=None).conversion_timeout_seconds == 900


def test_default_min_ssim(monkeypatch):
    assert CoreSettings().default_min_ssim == 0.97
    monkeypatch.setenv("CONVERTLY_DEFAULT_MIN_SSIM", "0.4")
    with pytest.raises(ValidationError):
        CoreSettings()


def test_max_table_cells_default_and_env(monkeypatch, use_core_settings):
    from convertly_core import core_settings as module

    assert get_settings().max_table_cells == 50_000_000
    monkeypatch.setenv("CONVERTLY_MAX_TABLE_CELLS", "10")
    use_core_settings(CoreSettings())
    assert module.core_settings.max_table_cells == 10


def test_batch_limits_default_to_500_items_and_the_storage_quota():
    from convertly_core.settings import Settings

    configured = Settings(_env_file=None, session_storage_quota=123)
    assert configured.max_batch_items == 500
    assert configured.max_open_batches == 5
    assert configured.batch_bytes_limit == 123
    assert Settings(_env_file=None, max_batch_bytes=7).batch_bytes_limit == 7


def test_zip_uncompressed_limit_defaults_to_the_storage_quota():
    from convertly_core.settings import Settings

    assert Settings(_env_file=None, session_storage_quota=10).zip_uncompressed_limit == 10
    s = Settings(_env_file=None, session_storage_quota=10, max_zip_uncompressed_size=5)
    assert s.zip_uncompressed_limit == 5
    assert Settings(_env_file=None).max_zip_ratio == 100
