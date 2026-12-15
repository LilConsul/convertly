"""Set the one version `convertly-cli` and `convertly-core` share, or check a release tag.

The version is written in four places: both `pyproject.toml` files, the CLI's exact dependency on
the core, and `convertly_core.__version__` (a literal, because Tab completion reads it on its fast
path). A bump changes all four or, when one is not found, none.

`make bump VERSION=X.Y.Z` runs this and then refreshes `uv.lock` and the API schema. The release
workflow runs `--check` on the tag:

    python .github/scripts/bump_version.py 0.2.0
    python .github/scripts/bump_version.py --check v0.2.0
"""

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_CORE = "src/backend/core/pyproject.toml"
_CLI = "src/backend/cli/pyproject.toml"
_INIT = "src/backend/core/convertly_core/__init__.py"

# File, then the text around the version: group 1, the version, group 2.
_PLACES = (
    (_CORE, re.compile(r'^(version = ")([^"]*)(")$', re.MULTILINE)),
    (_CLI, re.compile(r'^(version = ")([^"]*)(")$', re.MULTILINE)),
    (_CLI, re.compile(r'^( *"convertly-core\[all\]==)([^"]*)(",)$', re.MULTILINE)),
    (_INIT, re.compile(r'^(__version__ = ")([^"]*)(")$', re.MULTILINE)),
)
FILES = tuple(dict.fromkeys(name for name, _ in _PLACES))
_VERSION = re.compile(r"(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}")


class BumpError(Exception):
    """The version cannot be read or changed; the message says why."""


def _read(root: Path) -> dict[str, str]:
    # Bytes, not read_text: line endings stay as they are.
    return {name: (root / name).read_bytes().decode() for name in FILES}


def _find(texts: dict[str, str], name: str, place: re.Pattern[str]) -> str:
    """The version at `place`, which has to be in the file exactly once."""
    found = place.findall(texts[name])
    if len(found) != 1:
        raise BumpError(f"{name}: expected one match of {place.pattern}, found {len(found)}")
    return found[0][1]


def agreed(texts: dict[str, str]) -> str:
    """The version in `texts`, the content of FILES; a BumpError when the four places disagree."""
    found = {_find(texts, name, place) for name, place in _PLACES}
    if len(found) != 1:
        raise BumpError(f"the version differs between files: {', '.join(sorted(found))}")
    return found.pop()


def current(root: Path) -> str:
    """The version in the code under `root`."""
    return agreed(_read(root))


def bump(root: Path, version: str) -> None:
    """Write `version` in all four places."""
    if _VERSION.fullmatch(version) is None:
        raise BumpError(f"{version!r} is not a version of the form X.Y.Z, e.g. 0.2.0")
    texts = _read(root)
    for name, place in _PLACES:
        _find(texts, name, place)
        texts[name] = place.sub(rf"\g<1>{version}\g<3>", texts[name])
    for name, text in texts.items():
        (root / name).write_bytes(text.encode())


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description="Set or check the CLI and core version.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("version", nargs="?", help="new version, X.Y.Z")
    group.add_argument("--check", metavar="TAG", help="fail unless TAG is v plus the version")
    args = parser.parse_args(argv)
    try:
        if args.check is None:
            bump(root, args.version)
            print(f"Version {args.version}")
            return 0
        expected = f"v{current(root)}"
        if args.check != expected:
            raise BumpError(f"tag {args.check} does not match the code, which needs {expected}")
    except BumpError as exc:
        print(f"bump_version: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
