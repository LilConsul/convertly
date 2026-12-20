"""Settings of the services: the API, the worker and the scheduler.

``Settings`` holds the service options (no prefix, read from the environment and the repo-root
``.env``) and composes the engine settings (``convertly_core.core_settings``) as ``settings.core``,
the same cached ``CoreSettings`` the engine reads. Import ``settings``, its cached instance.

The module builds ``settings`` when it is first imported, so only service code imports it. The
engine and the CLI read ``convertly_core.core_settings`` instead and never load this module.
"""

import functools
from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from convertly_core.core_settings import DEFAULT_MAX_INPUT_SIZE, CoreSettings, get_settings

# settings.py -> convertly_core -> core -> backend -> src -> repo root.
# `.parent` chains (not `parents[n]`) so this never raises inside a shallow container path.
BACKEND_ROOT = Path(__file__).resolve().parent.parent.parent
PROJECT_ROOT = BACKEND_ROOT.parent.parent
ENV_FILE = PROJECT_ROOT / ".env"

# Signs session tokens when SESSION_SECRET is unset. Fine for local development only: the API
# logs a warning when it is used, and docker-compose.prod.yml refuses to start without a secret.
DEV_SESSION_SECRET = "convertly-dev-session-secret-change-me"  # noqa: S105 - a known dev default
DEV_JOB_SECRET_KEY = "convertly-dev-job-secret-key-change-me"  # noqa: S105 - a known dev default

# The generated error-codes page on GitHub; a self-hosted deployment may serve its own copy.
DEFAULT_ERROR_DOCS_URL: Final = (
    "https://github.com/LilConsul/convertly/blob/master/docs/error-codes.md"
)

type LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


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
        hide_input_in_errors=True,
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
    log_format: Literal["text", "json"] = "text"  # json: one object per line, for log shippers
    # Restart the API on code changes (the Docker dev stack turns this on). Never in production.
    api_reload: bool = False
    metrics_enabled: bool = True
    # Where error bodies' `more_info` links: `{error_docs_url}#{code}` (docs/error-codes.md).
    error_docs_url: str = (
        DEFAULT_ERROR_DOCS_URL  # GET /metrics (outside /api/, never routed by nginx)
    )
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://localhost"],
    )
    # Proxies (IPs or CIDR ranges) whose X-Forwarded-* headers uvicorn trusts.
    forwarded_allow_ips: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["127.0.0.1"],
    )
    # HMAC key for session tokens; at least 32 characters. Required in production.
    session_secret: SecretStr = Field(default=SecretStr(DEV_SESSION_SECRET), min_length=32)
    # Shared by the API and workers to encrypt queued credentials. Required in production.
    job_secret_key: SecretStr = Field(default=SecretStr(DEV_JOB_SECRET_KEY), min_length=32)
    # Send the session cookie with `Secure`. Turn off only for local testing over plain HTTP.
    cookie_secure: bool = True
    session_ttl_seconds: int = Field(default=7 * 24 * 60 * 60, gt=0)  # sliding: renewed on use
    # Requests per minute and bucket; a session gets each number, an IP twice it (a NAT or an
    # office shares one IP). `session` (creating sessions) is counted per IP only, at its number.
    rate_limits_enabled: bool = True
    rate_limit_session_per_minute: int = Field(default=10, gt=0)
    rate_limit_upload_per_minute: int = Field(default=30, gt=0)
    rate_limit_write_per_minute: int = Field(default=60, gt=0)
    rate_limit_read_per_minute: int = Field(default=600, gt=0)
    # Bytes one session's unexpired files (uploads and results) may take; an upload over it is
    # refused, a result never is.
    session_storage_quota: int = Field(default=2_000_000_000, gt=0)
    # Conversions one session may have queued or running at once; a submit over it is refused.
    max_active_conversions: int = Field(default=10, gt=0)
    # Items (file x target pairs) one batch may have.
    max_batch_items: int = Field(default=500, gt=0)
    # Source bytes one batch may convert; unset means session_storage_quota (batch_bytes_limit).
    max_batch_bytes: int | None = Field(default=None, gt=0)
    # Bytes a zip may unpack to in total; unset means session_storage_quota (zip_uncompressed_limit).
    max_zip_uncompressed_size: int | None = Field(default=None, gt=0)
    # Most an entry of 1 MiB or more may expand compared with its compressed size (a zip bomb check).
    max_zip_ratio: int = Field(default=100, gt=0)
    # Unfinished batches one session may have at once; a batch over it is refused (429).
    max_open_batches: int = Field(default=5, gt=0)
    # Free disk bytes that must remain after an upload; below it an upload is refused (503).
    min_free_space: int = Field(default=1_000_000_000, ge=0)
    # Seconds a share link of a result lives unless its request asks otherwise (60 to 86400).
    share_link_ttl_seconds: int = Field(default=600, ge=60, le=86_400)
    # Input bytes from which a conversion goes to the slow queue, whatever its converter.
    slow_queue_min_size: int = Field(default=50_000_000, gt=0)
    # The queue this worker process serves. No default on purpose: a worker without it refuses to
    # start (see served_queue below), so a slow worker can never become a fast one.
    worker_queue: Literal["fast", "slow"] | None = None
    worker_concurrency: int = Field(default=2, gt=0)  # conversions one worker runs at once
    worker_heartbeat_seconds: int = Field(default=10, gt=0)  # worker:{id} lives 3x this long
    # How long a stopping worker waits for running jobs (compose stop_grace_period: this + 30 s).
    worker_shutdown_seconds: float = Field(default=300, gt=0)
    # Starts per conversion before a crash or a lost worker fails it.
    job_max_attempts: int = Field(default=3, gt=0)
    cancel_poll_seconds: float = Field(default=1, gt=0)  # how often a job checks its cancel flag
    # How long taskiq-redis's `autoclaim:*` lock lives, so a worker killed while holding it
    # cannot stall the others (it is held for one XAUTOCLAIM, milliseconds).
    autoclaim_lock_seconds: float = Field(default=30, gt=0)
    # Longest a whole conversion may run in the worker; at least core.tool_timeout_seconds
    # and core.media_timeout_seconds (below).
    conversion_timeout_seconds: float = Field(default=900, gt=0)
    # Lifetime of idem:{owner}:{key}: how long a retried POST returns the original conversion.
    idempotency_ttl_seconds: int = Field(default=24 * 60 * 60, gt=0)
    # How long a conversion may wait in a queue before the scheduler fails it as a timeout.
    queue_timeout_seconds: float = Field(default=86400, gt=0)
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
    def batch_bytes_limit(self) -> int:
        """The source bytes one batch may convert: `max_batch_bytes`, else the storage quota."""
        return self.session_storage_quota if self.max_batch_bytes is None else self.max_batch_bytes

    @property
    def zip_uncompressed_limit(self) -> int:
        """The bytes a zip may unpack to: `max_zip_uncompressed_size`, else the storage quota."""
        if self.max_zip_uncompressed_size is None:
            return self.session_storage_quota
        return self.max_zip_uncompressed_size

    @property
    def uses_dev_session_secret(self) -> bool:
        """True when session tokens are signed with the public development default."""
        return self.session_secret.get_secret_value() == DEV_SESSION_SECRET

    @field_validator("session_secret", "job_secret_key", mode="before")
    @classmethod
    def _masked_compose_secret(cls, value: object, info: ValidationInfo) -> object:
        # Compose overrides secrets inherited via env_file with empty values in services
        # that have no use for them.
        if value == "":
            return DEV_SESSION_SECRET if info.field_name == "session_secret" else DEV_JOB_SECRET_KEY
        return value

    @model_validator(mode="after")
    def _separate_service_secrets(self) -> Self:
        if self.job_secret_key == self.session_secret:
            raise ValueError("JOB_SECRET_KEY must differ from SESSION_SECRET")
        return self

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
    def _conversion_outlasts_a_tool(self) -> Self:
        for name, seconds in (
            ("CONVERTLY_TOOL_TIMEOUT_SECONDS", self.core.tool_timeout_seconds),
            ("CONVERTLY_MEDIA_TIMEOUT_SECONDS", self.core.media_timeout_seconds),
        ):
            if self.conversion_timeout_seconds < seconds:
                raise ValueError(
                    f"conversion_timeout_seconds ({self.conversion_timeout_seconds}) must be at "
                    f"least {name} ({seconds})"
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
