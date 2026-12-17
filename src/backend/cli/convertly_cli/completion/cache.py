"""The completion catalog on disk: one JSON file per Python environment, in the user cache folder.

Standard library only: the fast path reads it before Click or the registry is imported.
"""

import contextlib
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import convertly_core

if TYPE_CHECKING:
    from collections.abc import Mapping

# Bump on any change to the catalog's shape; an older file is then ignored and rewritten.
SCHEMA = 1
OVERRIDE_VAR = "CONVERTLY_CACHE_DIR"

# The catalog is JSON written by `catalog.build` and read back by `fast.py`: an adapter between
# the two, so its values stay `Any` rather than a model the fast path could not import.
type Catalog = dict[str, Any]


def current_version() -> str:
    """The convertly version a catalog must have been written by."""
    return convertly_core.__version__


def cache_dir(env: Mapping[str, str] = os.environ) -> Path:
    """`$CONVERTLY_CACHE_DIR`, else the platform's user cache folder plus `convertly`."""
    override = env.get(OVERRIDE_VAR, "")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = env.get("LOCALAPPDATA", "")
        return (Path(base) if base else Path.home() / "AppData" / "Local") / "convertly"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "convertly"
    xdg = Path(env.get("XDG_CACHE_HOME", ""))
    return (xdg if xdg.is_absolute() else Path.home() / ".cache") / "convertly"


def cache_path(env: Mapping[str, str] = os.environ) -> Path:
    """The catalog of this Python environment: each venv or tool install can offer other converters."""
    # 12 hex digits keep the name short; a clash between a user's few environments is not a risk.
    digest = hashlib.sha256(sys.prefix.encode()).hexdigest()[:12]
    return cache_dir(env) / f"completion-{SCHEMA}-{digest}.json"


def read(env: Mapping[str, str] = os.environ) -> Catalog | None:
    """The stored catalog, or None when it is missing, broken, or from another schema or version."""
    try:
        data = json.loads(cache_path(env).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(data, dict):
        return None
    data = cast("Catalog", data)
    if data.get("schema") != SCHEMA or data.get("version") != current_version():
        return None
    return data


def write(data: Mapping[str, object], env: Mapping[str, str] = os.environ) -> None:
    """Store `data` as this environment's catalog."""
    write_json(cache_path(env), data)


def write_json(path: Path, data: Mapping[str, object]) -> None:
    """Write `data` to `path` atomically: a reader sees the old file or the new one, never half of it."""
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
            json.dump(data, file, ensure_ascii=False, separators=(",", ":"))
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def clear(env: Mapping[str, str] = os.environ) -> list[Path]:
    """Delete every catalog and leftover temporary file, then the folder if it is empty."""
    folder = cache_dir(env)
    if not folder.is_dir():
        return []
    removed = []
    for pattern in ("completion-*.json", ".completion-*.tmp"):
        for file in folder.glob(pattern):
            file.unlink(missing_ok=True)
            removed.append(file)
    with contextlib.suppress(OSError):  # someone else's files are there too
        folder.rmdir()
    return removed
