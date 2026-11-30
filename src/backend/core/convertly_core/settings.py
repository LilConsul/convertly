"""Settings for convertly.

``Settings`` is the service configuration (API, worker), read from environment variables and the
repo-root ``.env`` file; import ``settings``, its cached instance. ``CoreSettings`` configures the
conversion engine, read from ``CONVERTLY_*`` variables, ``.env`` and ``convertly.toml``; get it
with ``get_settings()``.
"""

import functools
import tempfile
from pathlib import Path
from typing import Annotated, Literal

from pydantic import ByteSize, Field, field_validator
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


@functools.cache
def get_app_settings() -> Settings:
    """Return the process-wide service settings (built on first call, then cached)."""
    return Settings()


settings = get_app_settings()


class CoreSettings(BaseSettings):
    """Core configuration.

    Sources, highest priority first: init arguments, ``CONVERTLY_*`` environment
    variables, a ``.env`` file, a ``convertly.toml`` file in the working directory, then
    the defaults below.

    Attributes:
        temp_dir: Where per-conversion work directories are created.
        max_input_size: Largest accepted input file (accepts "200MB").
        max_image_pixels: Pillow decompression-bomb guard.
        max_pdf_pages: Largest accepted PDF, in pages.
        tool_timeout_seconds: Timeout for every external program call.
        default_min_ssim: Default WebP similarity threshold.
        ffmpeg_path: ffmpeg executable name or path.
        pandoc_path: pandoc executable name or path.
        soffice_path: LibreOffice executable name or path.
    """

    model_config = SettingsConfigDict(
        env_prefix="CONVERTLY_", env_file=".env", toml_file="convertly.toml", extra="ignore"
    )

    temp_dir: Path = Field(default_factory=lambda: Path(tempfile.gettempdir()))
    max_input_size: ByteSize = ByteSize(200_000_000)
    max_image_pixels: int = 100_000_000
    max_pdf_pages: int = 500
    tool_timeout_seconds: int = 300
    default_min_ssim: float = 0.97
    ffmpeg_path: str = "ffmpeg"
    pandoc_path: str = "pandoc"
    soffice_path: str = "soffice"

    @classmethod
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
    """The settings, read once per process. Call ``get_settings.cache_clear()`` to reload."""
    return CoreSettings()
