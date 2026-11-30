"""Option groups shared across converter branches (mixed in instead of deeper inheritance)."""

from pydantic import BaseModel

from convertly_core.options.config import OPTION_CONFIG
from convertly_core.options.types import Dimensions


class OptionGroup(BaseModel):
    """Base for option mixins."""

    model_config = OPTION_CONFIG


class Resizable(OptionGroup):
    """Adds a ``resize`` option to any converter that mixes it in."""

    resize: Dimensions | None = None
    """Fit within WIDTHxHEIGHT, keeping aspect ratio. Never upscales."""
