"""Verify downloads and extract the Linux binary for the CLI and worker build."""

import hashlib
import platform
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING

from convertly_cli.install.pandoc_builds import PANDOC

if TYPE_CHECKING:
    from convertly_cli.install.builds import Build


def matches(package: Path, build: Build) -> bool:
    """Check both release metadata fields before opening any archive."""
    if package.stat().st_size != build.size:
        return False
    with package.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == build.sha256


def extract_pandoc(package: Path, target: Path, build: Build) -> None:
    """Copy the regular executable from the verified Linux release."""
    with tarfile.open(package, "r:gz") as archive:
        member = archive.getmember(f"pandoc-{build.version}/bin/pandoc")
        source = archive.extractfile(member) if member.isfile() else None
        if source is None:
            raise tarfile.ExtractError("Missing Pandoc binary")
        with source, target.open("wb") as out:
            shutil.copyfileobj(source, out)


def _install_worker() -> None:
    """Build stage only. The worker image has no CLI dependencies."""
    build = PANDOC[f"linux-{platform.machine()}"]
    target = Path("/usr/local/bin/pandoc")
    with tempfile.TemporaryDirectory() as folder:
        package = Path(folder) / "pandoc.tar.gz"
        with urllib.request.urlopen(build.url, timeout=120) as response, package.open("wb") as out:  # noqa: S310 - pinned GitHub release
            shutil.copyfileobj(response, out)
        if not matches(package, build):
            raise ValueError("Unexpected Pandoc archive size or checksum")
        extract_pandoc(package, target, build)
    target.chmod(0o755)


if __name__ == "__main__":
    _install_worker()
