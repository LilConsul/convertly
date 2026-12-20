"""Settings of the conversion engine, shared by the CLI and the services.

``CoreSettings`` is read from ``CONVERTLY_*`` variables, a ``.env`` file and a ``convertly.toml``
file in the working directory, so the CLI works without any service configuration. Like the
service settings, it is built once on import: import the ``core_settings`` singleton
(``from convertly_core.core_settings import core_settings``). Tests swap it with the
``use_core_settings`` fixture (``core/tests/conftest.py``).

This module never imports the service settings (``convertly_core.settings``), so importing the
engine never reads or validates the API, worker and scheduler configuration.
"""

import functools
import tempfile
from pathlib import Path
from typing import override

from pydantic import ByteSize, Field
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

# Largest accepted input by default; the API's upload limit defaults to the same value.
DEFAULT_MAX_INPUT_SIZE = 200_000_000

# The SSIM bar a user may ask for: the setting, the `min_ssim` option and the CLI share it.
LOWEST_MIN_SSIM = 0.5
HIGHEST_MIN_SSIM = 1.0


class CoreSettings(BaseSettings):
    """Core configuration.

    Sources, highest priority first: init arguments, ``CONVERTLY_*`` environment
    variables, a ``.env`` file, a ``convertly.toml`` file in the working directory, then
    the defaults below.

    Attributes:
        temp_dir: Where per-conversion work directories are created.
        max_input_size: Largest accepted input file (accepts "200MB").
        max_image_pixels: Pillow decompression-bomb guard. PDF to image renders at most five
            times this over all selected pages.
        tool_timeout_seconds: Longest an external program (ffmpeg, LibreOffice, ...) may run.
        tool_memory_limit: Address-space limit per external program (accepts "1GB"); unset
            means none. Applied on Linux only, through ``prlimit``.
        max_media_seconds: Longest part of a video or recording one conversion may read.
        media_timeout_seconds: Longest one ffmpeg run may take, instead of
            ``tool_timeout_seconds``: encoding video takes longer than other tools.
        ffmpeg_path: The ffmpeg to run; unset means the one on PATH, else the copy
            ``convertly install ffmpeg`` made.
        pandoc_path: The Pandoc executable to run; unset means look on PATH.
        default_min_ssim: How close to the original a WebP must look (SSIM, 0.5-1.0) when no
            ``min_ssim`` is given.
        max_table_cells: Most cells (rows times columns) a table conversion may read.
    """

    model_config = SettingsConfigDict(
        env_prefix="CONVERTLY_", env_file=".env", toml_file="convertly.toml", extra="ignore"
    )

    temp_dir: Path = Field(default_factory=lambda: Path(tempfile.gettempdir()))
    max_input_size: ByteSize = ByteSize(DEFAULT_MAX_INPUT_SIZE)
    max_image_pixels: int = 100_000_000
    tool_timeout_seconds: float = Field(default=300, gt=0)
    tool_memory_limit: ByteSize | None = None
    max_media_seconds: float = Field(default=3600, gt=0)
    media_timeout_seconds: float = Field(default=900, gt=0)
    ffmpeg_path: Path | None = None
    pandoc_path: Path | None = None
    default_min_ssim: float = Field(default=0.97, ge=LOWEST_MIN_SSIM, le=HIGHEST_MIN_SSIM)
    max_table_cells: int = Field(default=50_000_000, gt=0)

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


core_settings = get_settings()
