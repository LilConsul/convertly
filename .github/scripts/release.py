"""Start a release: put the tag vX.Y.Z on the newest `master` of the remote.

The version comes from the code on that commit, so nothing local matters: neither the current
branch nor uncommitted work. The tag is created on the remote only. It starts release.yml, which
tests, builds and publishes to PyPI. Asks before it does anything; run it with `make release`:

    python .github/scripts/release.py
"""

import subprocess
import sys
from pathlib import Path

from bump_version import FILES, ROOT, BumpError, agreed

RUNS = "https://github.com/LilConsul/convertly/actions/workflows/release.yml"


class ReleaseError(Exception):
    """The release cannot start; the message says why."""


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", check=False
    )
    if done.returncode != 0:
        raise ReleaseError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout


def _confirmed(question: str) -> bool:
    try:
        return input(question).strip().lower() in {"y", "yes"}
    except EOFError:  # no terminal to answer in
        return False


def release(root: Path) -> None:
    """Ask, then tag the remote `master` with the version in its code."""
    _git(root, "fetch", "--quiet", "origin", "master")
    commit = _git(root, "rev-parse", "FETCH_HEAD").strip()
    version = agreed({name: _git(root, "show", f"{commit}:{name}") for name in FILES})
    tag = f"v{version}"
    if _git(root, "ls-remote", "--tags", "origin", f"refs/tags/{tag}").strip():
        raise ReleaseError(
            f"{tag} is already tagged. For a new version run make bump VERSION=X.Y.Z "
            "and merge that change first."
        )
    print(f"Release {tag} from master:")
    print(_git(root, "log", "-1", "--format=  %h %s", commit).rstrip())
    print("PyPI never accepts the same version twice, so this cannot be undone.")
    if not _confirmed(f"Publish {tag}? [y/N] "):
        raise ReleaseError("stopped, nothing was published")
    _git(root, "push", "--quiet", "origin", f"{commit}:refs/tags/{tag}")
    print(f"Tagged {tag}. Follow the release, and approve it if asked: {RUNS}")


def main(root: Path = ROOT) -> int:
    try:
        release(root)
    except (ReleaseError, BumpError) as exc:
        print(f"release: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
