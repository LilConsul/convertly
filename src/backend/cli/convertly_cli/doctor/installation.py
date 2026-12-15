"""The facts `convertly doctor` reports about the installation: no rendering, only data.

Everything comes from `importlib.metadata`, the completion module and the file system, so it
works the same for an editable checkout and an installed package.
"""

import json
import re
import sys
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse
from urllib.request import url2pathname

import convertly_core
from convertly_cli.completion.cache import cache_path
from convertly_cli.completion.install import MARKER, hook_files, script_path
from convertly_cli.completion.words import SHELLS

CLI_DIST = "convertly-cli"
CORE_DIST = "convertly-core"

# `name[extras] specifier ; marker`: the only forms the project's metadata uses.
_REQUIREMENT = re.compile(
    r"""^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*
        (?P<spec>[<>=!~][^;]*?)?\s*(?:;\s*(?P<marker>.*?))?\s*$""",
    re.VERBOSE,
)
_EXTRA = re.compile(r"""extra\s*==\s*['"]([^'"]+)['"]""")


@dataclass(frozen=True, slots=True)
class Install:
    """Which convertly runs: its version, interpreter, environment and, if editable, its checkout."""

    version: str
    python: str
    executable: str
    environment: str
    editable_source: str | None


@dataclass(frozen=True, slots=True)
class Package:
    """A Python package convertly needs: what it asks for and what is installed.

    `wanted` is the version specifier as written ("==13.0.0", ">=2.2.0", or "" for none).
    """

    name: str
    wanted: str
    installed: str | None
    required_by: str
    optional_extra: str | None

    @property
    def pinned(self) -> str | None:
        """The version of an `==` pin, else None: only pins are judged."""
        return self.wanted[2:].strip() if self.wanted.startswith("==") else None

    @property
    def problem(self) -> Literal["missing", "mismatch"] | None:
        if self.installed is None:
            return "missing"
        if self.pinned is not None and self.pinned != self.installed:
            return "mismatch"
        return None

    @property
    def blocking(self) -> bool:
        """Whether `--strict` fails on it: a mismatch, or a missing package that is not optional."""
        return self.problem == "mismatch" or (
            self.problem == "missing" and self.optional_extra is None
        )


@dataclass(frozen=True, slots=True)
class Completion:
    """Tab completion for one shell: its script, and the start-up file that loads it."""

    shell: str
    script: str
    script_exists: bool
    hook_file: str | None

    @property
    def installed(self) -> bool:
        """Fish loads its script by itself; the other shells also need the hook line."""
        return self.script_exists and (self.shell == "fish" or self.hook_file is not None)


def _editable_source() -> str | None:
    """The checkout `convertly-cli` was installed from, when `direct_url.json` says editable."""
    try:
        raw = metadata.distribution(CLI_DIST).read_text("direct_url.json")
        data = json.loads(raw) if raw is not None else {}
        if not data.get("dir_info", {}).get("editable"):
            return None
        return url2pathname(urlparse(data["url"]).path)
    except metadata.PackageNotFoundError, ValueError, KeyError, AttributeError:
        return None


def install() -> Install:
    """The running convertly: version, Python, environment and where an editable one lives."""
    return Install(
        version=convertly_core.__version__,
        python=sys.version.split()[0],
        executable=sys.executable,
        environment=sys.prefix,
        editable_source=_editable_source(),
    )


def _requirements(dist: str) -> list[tuple[str, str, str | None]]:
    """`(name, specifier, extra)` of every requirement of `dist`, extras included."""
    out: list[tuple[str, str, str | None]] = []
    for line in metadata.requires(dist) or []:
        match = _REQUIREMENT.match(line)
        if match is None:
            continue
        found = _EXTRA.search(match["marker"] or "")
        out.append((match["name"], (match["spec"] or "").replace(" ", ""), found and found[1]))
    return out


def _installed(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def packages() -> list[Package]:
    """Every requirement of `convertly-cli` and `convertly-core`, with the installed version.

    `convertly-core` is reported as the install itself, and the core's `convertly-core[all]`
    entry only points back at itself, so neither is listed.
    """
    out: list[Package] = []
    for dist in (CLI_DIST, CORE_DIST):
        for name, spec, extra in _requirements(dist):
            if name.lower().replace("_", "-") == CORE_DIST:
                continue
            out.append(Package(name, spec, _installed(name), dist, extra))
    return out


def _hook_file(shell: str) -> str | None:
    for file in hook_files(shell):
        try:
            if MARKER in file.read_text(encoding="utf-8", errors="replace"):
                return str(file)
        except OSError:
            continue
    return None


def completions() -> tuple[list[Completion], str, bool]:
    """Per shell what is installed, then the completion cache file and whether it exists."""
    shells = []
    for shell in SHELLS:
        script = script_path(shell)
        shells.append(Completion(shell, str(script), script.is_file(), _hook_file(shell)))
    cache = cache_path()
    return shells, str(cache), Path(cache).is_file()
