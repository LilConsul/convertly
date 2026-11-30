"""Application settings, read from environment variables and the repo-root ``.env`` file.

Import ``settings`` from here; it is the one cached ``Settings`` instance for the process.
"""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# settings.py -> convertly_core -> core -> backend -> src -> repo root.
# `.parent` chains (not `parents[n]`) so this never raises inside a shallow container path.
BACKEND_ROOT = Path(__file__).resolve().parent.parent.parent
PROJECT_ROOT = BACKEND_ROOT.parent.parent
ENV_FILE = PROJECT_ROOT / ".env"

type LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Configuration shared by the API, the worker and the CLI."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",  # the shared .env also holds variables for other services (e.g. VITE_*)
        frozen=True,
    )

    redis_url: str = "redis://localhost:6379/0"
    storage_dir: Path = BACKEND_ROOT / "storage"
    max_upload_size: int = Field(default=100 * 1024 * 1024, gt=0)  # bytes
    file_ttl_seconds: int = Field(default=60 * 60, gt=0)  # how long uploads/results are kept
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


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings singleton (built on first call, then cached)."""
    return Settings()


settings = get_settings()
