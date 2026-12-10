"""A quick, never-failing guess at a file's format, for the pre-scan and tab completion."""

import logging
from pathlib import Path

from convertly_core.formats import detect_format

logger = logging.getLogger(__name__)


def detect_source(file: str | Path | None) -> str | None:
    """The format of `file` from its first bytes, or None when it cannot be told.

    Never raises: it only picks which options to offer, and the conversion itself checks the
    file properly. Text formats are not validated, so a large file is never read in full.
    """
    if file is None or not Path(file).is_file():
        return None
    try:
        return detect_format(Path(file), check_text=False)
    except Exception:
        logger.debug("cannot detect %s", file, exc_info=True)
        return None
