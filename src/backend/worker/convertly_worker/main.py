"""Placeholder worker entrypoint. The taskiq + Redis queue will be wired in here."""

import logging

from convertly_core.settings import settings

logger = logging.getLogger(__name__)


def run() -> None:
    """Worker entry point (queue not wired yet)."""
    logging.basicConfig(level=settings.log_level)
    logger.info("Storage directory: %s", settings.storage_dir)
    print("convertly-worker: queue not wired up yet.")  # noqa: T201 - placeholder until real logging/queue exists
