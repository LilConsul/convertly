"""How convertly was installed, and the command that repairs that installation.

Standard library only: the CLI asks for the command when one of its packages is missing.
"""

import json
import sys
from importlib import metadata
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

_CHECKOUT = "make install-cli, or uv sync in src/backend"


def editable_source(dist: str) -> str | None:
    """The checkout `dist` was installed from, when its `direct_url.json` says editable.

    Args:
        dist: Distribution name, e.g. ``"convertly-core"``.

    Returns:
        The folder, or None for a normal install and for missing or damaged metadata.
    """
    try:
        raw = metadata.distribution(dist).read_text("direct_url.json")
        data = json.loads(raw) if raw is not None else {}
        if not data.get("dir_info", {}).get("editable"):
            return None
        return url2pathname(urlparse(data["url"]).path)
    except metadata.PackageNotFoundError, ValueError, KeyError, AttributeError, TypeError:
        return None


def reinstall_command() -> str:
    """The command that reinstalls convertly with every package it needs."""
    # First, because `make install-cli` is a uv tool as well and has a receipt.
    if editable_source("convertly-core") is not None:
        return _CHECKOUT
    environment = Path(sys.prefix)
    if (environment / "uv-receipt.toml").is_file():
        return "uv tool install --python 3.14 --reinstall convertly-cli"
    if (environment / "pipx_metadata.json").is_file():
        return "pipx reinstall convertly-cli"
    return "python -m pip install --force-reinstall convertly-cli"
