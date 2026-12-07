"""Settings for convertly.

Two layers, one object for the services:

- ``CoreSettings`` configures the conversion engine. It is read from ``CONVERTLY_*`` variables,
  ``.env`` and ``convertly.toml``, so the CLI works without any service configuration. The engine
  and converters get it with ``get_settings()``.
- ``Settings`` is the one model the API and the worker use. It holds the service options (no
  prefix, read from the environment and the repo-root ``.env``) and composes the engine settings
  as ``settings.core``, the same cached ``CoreSettings`` the engine reads. Import ``settings``,
  its cached instance.
"""

import functools
import tempfile
from pathlib import Path
from typing import Annotated, Literal, Self, override

from pydantic import ByteSize, Field, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    NoDecode,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

# settings.py -> convertly_core -> core -> backend -> src -> repo root.
# `.parent` chains (not `parents[n]`) so this never raises inside a shallow container path.
BACKEND_ROOT = Path(__file__).resolve().parent.parent.parent
PROJECT_ROOT = BACKEND_ROOT.parent.parent
ENV_FILE = PROJECT_ROOT / ".env"

# Largest accepted input by default; the API's upload limit defaults to the same value.
DEFAULT_MAX_INPUT_SIZE = 200_000_000

# Signs session tokens when SESSION_SECRET is unset. Fine for local development only: the API
# logs a warning when it is used, and docker-compose.prod.yml refuses to start without a secret.
DEV_SESSION_SECRET = "convertly-dev-session-secret-change-me"  # noqa: S105 - a known dev default

type LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class CoreSettings(BaseSettings):
    """Core configuration.

    Sources, highest priority first: init arguments, ``CONVERTLY_*`` environment
    variables, a ``.env`` file, a ``convertly.toml`` file in the working directory, then
    the defaults below.

    Attributes:
        temp_dir: Where per-conversion work directories are created.
        max_input_size: Largest accepted input file (accepts "200MB").
        max_image_pixels: Pillow decompression-bomb guard.
        tool_timeout_seconds: Longest an external program (ffmpeg, LibreOffice, ...) may run.
    """

    model_config = SettingsConfigDict(
        env_prefix="CONVERTLY_", env_file=".env", toml_file="convertly.toml", extra="ignore"
    )

    temp_dir: Path = Field(default_factory=lambda: Path(tempfile.gettempdir()))
    max_input_size: ByteSize = ByteSize(DEFAULT_MAX_INPUT_SIZE)
    max_image_pixels: int = 100_000_000
    tool_timeout_seconds: float = Field(default=300, gt=0)

    @classmethod
    @override
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Add ``convertly.toml`` as the lowest-priority source (file secrets unused)."""
        return init_settings, env_settings, dotenv_settings, TomlConfigSettingsSource(settings_cls)


@functools.cache
def get_settings() -> CoreSettings:
    """The engine settings, read once per process. ``get_settings.cache_clear()`` reloads."""
    return CoreSettings()


class Settings(BaseSettings):
    """The one configuration model of the API and the worker.

    Attributes:
        core: The engine settings (``CONVERTLY_*``), the instance ``get_settings()`` returns.
    """

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",  # the shared .env also holds variables for other services (e.g. VITE_*)
        frozen=True,
    )

    redis_url: str = "redis://localhost:6379/0"
    # Socket and connect timeout of every Redis call, so a dead Redis is a 503, not a hang.
    redis_timeout_seconds: float = Field(default=5, gt=0)
    # Approximate length each queue stream is trimmed to on every enqueue. Keep it far above any real
    # backlog: trimming also drops entries no worker has acknowledged yet.
    queue_maxlen: int = Field(default=10_000, gt=0)
    storage_dir: Path = BACKEND_ROOT / "storage"
    # bytes; at most core.max_input_size, or the worker would reject accepted uploads
    max_upload_size: int = Field(default=DEFAULT_MAX_INPUT_SIZE, gt=0)
    file_ttl_seconds: int = Field(default=24 * 60 * 60, gt=0)  # how long uploads/results are kept
    log_level: LogLevel = "INFO"
    # Restart the API on code changes (the Docker dev stack turns this on). Never in production.
    api_reload: bool = False
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://localhost"],
    )
    # Proxies (IPs or CIDR ranges) whose X-Forwarded-* headers uvicorn trusts.
    forwarded_allow_ips: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["127.0.0.1"],
    )
    # HMAC key for session tokens; at least 32 characters. Required in production.
    session_secret: SecretStr = Field(default=SecretStr(DEV_SESSION_SECRET), min_length=32)
    # Send the session cookie with `Secure`. Turn off only for local testing over plain HTTP.
    cookie_secure: bool = True
    session_ttl_seconds: int = Field(default=7 * 24 * 60 * 60, gt=0)  # sliding: renewed on use
    # Input bytes from which a conversion goes to the slow queue, whatever its converter.
    slow_queue_min_size: int = Field(default=50_000_000, gt=0)
    # The queue this worker process serves. No default on purpose: a worker without it refuses to
    # start (see convertly_worker.app.worker_queue), so a slow worker can never become a fast one.
    worker_queue: Literal["fast", "slow"] | None = None
    worker_concurrency: int = Field(default=2, gt=0)  # conversions one worker runs at once
    worker_heartbeat_seconds: int = Field(default=10, gt=0)  # worker:{id} lives 3x this long
    # How long a stopping worker waits for running jobs (compose stop_grace_period: this + 30 s).
    worker_shutdown_seconds: float = Field(default=300, gt=0)
    # Starts per conversion before a crash or a lost worker fails it.
    job_max_attempts: int = Field(default=3, gt=0)
    cancel_poll_seconds: float = Field(default=1, gt=0)  # how often a job checks its cancel flag
    # Lifetime of idem:{owner}:{key}: how long a retried POST returns the original conversion.
    idempotency_ttl_seconds: int = Field(default=24 * 60 * 60, gt=0)
    # How often the scheduler sweeps: lost jobs, expiry, stale pins, orphan blobs.
    cleanup_interval_seconds: float = Field(default=60, gt=0)
    # How often the scheduler checks the disk against Redis (unknown blobs, leaked orphans, tmp/).
    reconcile_interval_seconds: float = Field(default=3600, gt=0)
    # How long an orphan blob (refs 0), an unknown file in blobs/ or a stale tmp/ file waits
    # before it is deleted; an upload of the same content in between rescues an orphan.
    blob_grace_seconds: float = Field(default=300, gt=0)
    scheduler_tick_seconds: float = Field(default=1, gt=0)  # dispatch interval; renews the lock
    # TTL of scheduler:lock: at least 1 ms (a valid PX) and 3 ticks (checked below).
    scheduler_lock_seconds: float = Field(default=15, ge=0.001)
    core: CoreSettings = Field(default_factory=get_settings)

    @property
    def served_queue(self) -> Literal["fast", "slow"]:
        """The queue this worker serves; a worker never guesses, so a missing one is an error."""
        if self.worker_queue is None:
            raise RuntimeError(
                "WORKER_QUEUE is not set: start a worker with it set to fast or slow"
            )
        return self.worker_queue

    @property
    def uses_dev_session_secret(self) -> bool:
        """True when session tokens are signed with the public development default."""
        return self.session_secret.get_secret_value() == DEV_SESSION_SECRET

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("cors_origins", "forwarded_allow_ips", mode="before")
    @classmethod
    def _split_comma_list(cls, value: object) -> object:
        """Accept a comma-separated string, e.g. ``CORS_ORIGINS=http://a,http://b``."""
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def _upload_fits_engine_limit(self) -> Self:
        if self.max_upload_size > self.core.max_input_size:
            raise ValueError(
                f"max_upload_size ({self.max_upload_size}) exceeds "
                f"CONVERTLY_MAX_INPUT_SIZE ({self.core.max_input_size})"
            )
        return self

    @model_validator(mode="after")
    def _lock_outlives_the_ticks(self) -> Self:
        # The lock is renewed once per tick: without a margin it expires between renewals and
        # a second scheduler could lead at the same time.
        if self.scheduler_lock_seconds < 3 * self.scheduler_tick_seconds:
            raise ValueError(
                f"scheduler_lock_seconds ({self.scheduler_lock_seconds}) must be at least "
                f"3 x scheduler_tick_seconds ({self.scheduler_tick_seconds})"
            )
        return self


@functools.cache
def get_app_settings() -> Settings:
    """Return the process-wide service settings (built on first call, then cached)."""
    return Settings()


settings = get_app_settings()
