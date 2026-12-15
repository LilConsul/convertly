# Installable CLI Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Approved | 2026-12-15 | 2026-12-15 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `uv tool install convertly-cli` (or pipx, pip) gives a working `convertly`, and pushing a tag `vX.Y.Z` publishes it to PyPI and GitHub Releases.

**Architecture:** `convertly-cli` and `convertly-core` become publishable packages with one shared version and an exact dependency between them. Two standard-library scripts in `.github/scripts/` do the version bump and the smoke test of built wheels. `release.yml` runs verify, build, smoke, publish core, publish cli, release; `ci.yml` runs the build and smoke part on backend PRs.

**Tech Stack:** Python 3.14, uv and `uv_build`, pipx, GitHub Actions, PyPI trusted publishing (OIDC).

**Spec:** [`docs/superpowers/specs/2026-12-15-cli-release-design.md`](../specs/2026-12-15-cli-release-design.md)

## Global Constraints

- Python stays `==3.14.*`. Only `convertly-cli` and `convertly-core` are published; the command stays `convertly`.
- The docs always name the package `convertly-cli`: `convertly` on PyPI is an unrelated tool.
- `convertly-cli` depends on `convertly-core[all]==<same version>`.
- This plan does not bump the version: the code stays `0.1.0`, and `v0.2.0` is the first release, made afterwards.
- `__version__` stays a literal in `convertly_core/__init__.py`.
- Scripts in `.github/scripts/` use only the standard library (CI runs them with `--no-project`).
- No PyPI token anywhere. Only publish jobs get `id-token: write`, only the release job `contents: write`.
- Actions are pinned to a full SHA with the tag in a comment. LF line endings, UTF-8. Never `--no-verify`.
- Makefile recipes use no shell syntax (see the comment at its top).
- Never push a `v*` tag, create accounts or change repository settings: a maintainer does that.

## Review Focus

1. `make install-cli` is also a uv tool, so it has `uv-receipt.toml`: it must still get the checkout hint (Task 1).
2. Missing or damaged package metadata: the hint is still printed, never a traceback (Task 1).
3. `make bump VERSION=v0.3.0` or `0.3`: refused with a clear message, no file changed (Task 3).
4. A file the bump expects has changed shape: it stops before writing anything, never half a bump (Task 3).
5. Between releases the repository has the same version as PyPI: the smoke test must test the built wheels, not PyPI's copy (Task 4).

## Files

| File | Responsibility |
|:--|:--|
| `src/backend/core/convertly_core/install_hint.py` (new) | how convertly was installed, and the command that repairs it |
| `LICENSE`, `src/backend/{core,cli}/LICENSE` (new) | MIT, three identical copies |
| `src/backend/{core,cli}/README.md` (new) | the PyPI pages |
| `src/backend/integration_tests/test_release_metadata.py` (new) | versions, dependency and licenses agree |
| `.github/scripts/bump_version.py`, `test_bump_version.py` (new) | set and check the version |
| `.github/scripts/smoke_cli.py`, `test_smoke_cli.py` (new) | install built wheels away from the checkout and convert a file |
| `.github/workflows/release.yml` (new), `ci.yml` | release pipeline, PR package check |
| `docs/howto/release.md` (new), `README.md`, `docs/cli/`, `AGENTS.md` | how to install and how to release |

---

### Task 1: Install hints that match the installation

**Files:**
- Create: `src/backend/core/convertly_core/install_hint.py`
- Modify: `core/convertly_core/framework/requirements.py`, `cli/convertly_cli/doctor/command.py`, `cli/convertly_cli/doctor/installation.py`, `cli/convertly_cli/main.py`
- Test: `src/backend/core/tests/test_install_hint.py`

**Interfaces:**
- Produces: `editable_source(dist: str) -> str | None` and `reinstall_command() -> str` in `convertly_core.install_hint`.

- [ ] **Step 1: Write the failing tests**

```python
import json
import subprocess
import sys
from importlib import metadata

import pytest

from convertly_core import install_hint

CHECKOUT = "make install-cli, or uv sync in src/backend"
EDITABLE = json.dumps({"url": "file:///D:/code/convertly", "dir_info": {"editable": True}})


class FakeDist:
    def __init__(self, direct_url):
        self.direct_url = direct_url

    def read_text(self, _name):
        return self.direct_url


@pytest.fixture
def env(tmp_path, monkeypatch):
    """An environment that is not a checkout; `sys.prefix` is an empty folder."""
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(metadata, "distribution", lambda _: FakeDist(None))
    return tmp_path


@pytest.mark.parametrize(
    ("marker", "hint"),
    [
        ("uv-receipt.toml", "uv tool install --reinstall convertly-cli"),
        ("pipx_metadata.json", "pipx reinstall convertly-cli"),
        (None, "python -m pip install --force-reinstall convertly-cli"),
    ],
)
def test_hint_matches_the_installer(env, marker, hint):
    if marker is not None:
        (env / marker).touch()
    assert install_hint.reinstall_command() == hint


def test_editable_uv_tool_is_a_checkout(env, monkeypatch):
    (env / "uv-receipt.toml").touch()
    monkeypatch.setattr(metadata, "distribution", lambda _: FakeDist(EDITABLE))
    assert install_hint.reinstall_command() == CHECKOUT


@pytest.mark.parametrize("raw", ["not json", "[]", "{}", '{"dir_info": {"editable": true}}'])
def test_damaged_metadata_is_not_editable(env, monkeypatch, raw):
    monkeypatch.setattr(metadata, "distribution", lambda _: FakeDist(raw))
    assert install_hint.editable_source("convertly-core") is None
    assert install_hint.reinstall_command().startswith("python -m pip")


def test_missing_metadata_still_gives_a_hint(env, monkeypatch):
    def missing(name):
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "distribution", missing)
    assert install_hint.reinstall_command().startswith("python -m pip")


def test_needs_only_the_standard_library():
    code = (
        "import sys, convertly_core.install_hint;"
        "bad = {'pydantic', 'PIL', 'click'} & set(sys.modules);"
        "assert not bad, bad"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
```

- [ ] **Step 2: Run them and see them fail**

Run in `src/backend`: `uv run pytest core/tests/test_install_hint.py -n 0 -q`
Expected: FAIL, `cannot import name 'install_hint'`

- [ ] **Step 3: Implement `install_hint.py`**

Move the body of `_editable_source` from `doctor/installation.py` into `editable_source(dist)`, also catching
`TypeError`. `reinstall_command()` checks in this order: `editable_source("convertly-core")`, then
`uv-receipt.toml` in `sys.prefix`, then `pipx_metadata.json` in `sys.prefix`, then pip. Return the exact
strings from the tests.

- [ ] **Step 4: Use it everywhere**

- `requirements.py`: delete `MODULE_INSTALL`; `Module.install_hint()` returns `reinstall_command()`. Drop the
  "Not on PyPI" comment.
- `doctor/command.py`: the `package(s) to fix` line uses `reinstall_command()`.
- `doctor/installation.py`: `install()` calls `editable_source(CLI_DIST)`; `_editable_source` is gone.
- `main.py`: the message ends with `Reinstall it: {reinstall_command()}.`; import the function inside the
  `except` branch, so Tab stays fast.

- [ ] **Step 5: Run the core and cli tests**

Run: `uv run pytest core/tests cli/tests -q`
Expected: PASS. The existing `make install-cli` assertions still hold, because the workspace is editable.

- [ ] **Step 6: Commit**

```bash
git add src/backend/core src/backend/cli
git commit -m "feat(be): match install hints to how convertly was installed"
```

---

### Task 2: Publishable packages

**Files:**
- Create: `LICENSE`, `src/backend/core/LICENSE`, `src/backend/cli/LICENSE`, `src/backend/core/README.md`, `src/backend/cli/README.md`
- Modify: `src/backend/core/pyproject.toml`, `src/backend/cli/pyproject.toml`, `src/backend/uv.lock`, `Makefile` (`install-cli`)
- Modify: `src/backend/core/tests/test_public_api.py`, `src/backend/cli/tests/test_app.py`
- Test: `src/backend/integration_tests/test_release_metadata.py`

**Interfaces:**
- Produces: the dependency line `"convertly-core[all]==0.1.0",` in `cli/pyproject.toml`, which Task 3 rewrites.

- [ ] **Step 1: Write the failing tests**

```python
import tomllib
from pathlib import Path

import convertly_core

BACKEND = Path(__file__).parents[1]
REPO = BACKEND.parents[1]


def project(member):
    return tomllib.loads((BACKEND / member / "pyproject.toml").read_text("utf-8"))["project"]


def test_cli_and_core_share_one_version():
    version = convertly_core.__version__
    assert project("core")["version"] == version
    assert project("cli")["version"] == version
    assert f"convertly-core[all]=={version}" in project("cli")["dependencies"]


def test_license_copies_are_identical():
    text = (REPO / "LICENSE").read_text("utf-8")
    assert text.startswith("MIT License")
    for member in ("core", "cli"):
        assert (BACKEND / member / "LICENSE").read_text("utf-8") == text


def test_both_packages_have_pypi_metadata():
    for member in ("core", "cli"):
        meta = project(member)
        assert meta["license"] == "MIT"
        assert meta["license-files"] == ["LICENSE"]
        assert meta["readme"] == "README.md"
        assert meta["urls"]["Repository"] == "https://github.com/LilConsul/convertly"


def test_package_readmes_use_absolute_links():
    for member in ("core", "cli"):
        text = (BACKEND / member / "README.md").read_text("utf-8")
        assert text.count("](") == text.count("](https://")
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest integration_tests/test_release_metadata.py -n 0 -q`
Expected: 4 failed

- [ ] **Step 3: Add the licenses, READMEs and metadata**

- License: the standard MIT text, `Copyright (c) 2026 convertly contributors`, three identical files.
- Both `pyproject.toml`: `readme`, `license = "MIT"`, `license-files = ["LICENSE"]`, classifiers for Python
  3.14, the OS-independent classifier, and `[project.urls]` with Homepage, Repository, Issues, Changelog
  (`https://github.com/LilConsul/convertly/releases`). No license classifier: PyPI rejects it next to
  `license`.
- `cli/pyproject.toml`: replace `"convertly-core"` with `"convertly-core[all]==0.1.0"`.
- `cli/README.md`: what it does, the uv, pipx and pip commands (uv first), three examples from the root
  README, a link to the CLI guide on GitHub. `core/README.md`: one paragraph that says it is the engine and
  that people want `convertly-cli`.
- Version literals in `test_public_api.py` and `test_app.py` (two places): compare with the version read from
  `importlib.metadata.version("convertly-core")` in the first and `convertly_core.__version__` in the second.

- [ ] **Step 4: Simplify `make install-cli` and refresh the lock file**

In the recipe, `"./$(BACKEND)/core[all]"` becomes `./$(BACKEND)/core`. Then run `uv lock` and
`uv sync --all-extras` in `src/backend`.

- [ ] **Step 5: Check the tests and a development install**

Run: `uv run pytest -q`, expected PASS. Then, with `UV_TOOL_DIR` and `UV_TOOL_BIN_DIR` set to new temporary
folders so the user's own install is untouched, run the `uv tool install` line of the recipe and the
installed `convertly doctor --strict`.
Expected: `Source: editable from ...`, last line `All requirements found.`, exit code 0.

- [ ] **Step 6: Commit**

```bash
git add LICENSE Makefile src/backend
git commit -m "build(be): make the CLI and core publishable"
```

---

### Task 3: One command to bump the version

**Files:**
- Create: `.github/scripts/bump_version.py`
- Modify: `Makefile` (target, help text, `.PHONY`)
- Test: `.github/scripts/test_bump_version.py`

**Interfaces:**
- Produces: `bump(root: Path, version: str) -> None`, `current(root: Path) -> str` and
  `class BumpError(Exception)`.
- Produces: `python .github/scripts/bump_version.py X.Y.Z`, and `--check vX.Y.Z`, which exits 0 when the tag
  matches the code and 1 with a message when it does not.

- [ ] **Step 1: Write the failing tests**

A `repo` fixture copies the real `core/pyproject.toml`, `cli/pyproject.toml` and
`core/convertly_core/__init__.py` into `tmp_path` under the same relative paths, so a change in their shape
fails here. `snapshot(root)` returns `{path: bytes}` of the three files.

```python
def test_bump_changes_all_four_places(repo):
    bump(repo, "9.8.7")
    core = (repo / "src/backend/core/pyproject.toml").read_text("utf-8")
    cli = (repo / "src/backend/cli/pyproject.toml").read_text("utf-8")
    init = (repo / "src/backend/core/convertly_core/__init__.py").read_text("utf-8")
    assert 'version = "9.8.7"' in core
    assert 'version = "9.8.7"' in cli
    assert '"convertly-core[all]==9.8.7"' in cli
    assert '__version__ = "9.8.7"' in init
    assert current(repo) == "9.8.7"


def test_bump_keeps_lf_line_endings(repo):
    bump(repo, "9.8.7")
    assert all(b"\r" not in data for data in snapshot(repo).values())


@pytest.mark.parametrize("version", ["v0.3.0", "0.3", "0.3.0rc1", "", "0.3.0 "])
def test_bump_refuses_other_versions(repo, version):
    before = snapshot(repo)
    with pytest.raises(BumpError, match=r"X\.Y\.Z"):
        bump(repo, version)
    assert snapshot(repo) == before


def test_bump_writes_nothing_when_a_file_changed_shape(repo):
    cli = repo / "src/backend/cli/pyproject.toml"
    cli.write_text(cli.read_text("utf-8").replace("convertly-core[all]==", "other=="), "utf-8")
    before = snapshot(repo)
    with pytest.raises(BumpError, match="cli/pyproject.toml"):
        bump(repo, "9.8.7")
    assert snapshot(repo) == before


def test_check_compares_the_tag(repo, capsys):
    bump(repo, "9.8.7")
    assert main(["--check", "v9.8.7"], root=repo) == 0
    assert main(["--check", "v9.8.8"], root=repo) == 1
    assert main(["--check", "9.8.7"], root=repo) == 1
    assert "9.8.7" in capsys.readouterr().err
```

- [ ] **Step 2: Run them and see them fail**

Run from the repository root:
`uv run --project src/backend --frozen pytest .github/scripts/test_bump_version.py -q -p no:cacheprovider`
Expected: FAIL, no module `bump_version`. Import it the way `test_docs_headers.py` imports its script.

- [ ] **Step 3: Implement `bump_version.py`**

Also `main(argv: list[str], root: Path = <repository root>) -> int`; it prints a `BumpError` to stderr and
returns 1. Error messages name files with forward slashes on every system. Each place is an anchored regex
that has to match exactly once. Compute all new texts first, then
write them as bytes.

- [ ] **Step 4: Add `make bump`**

Without `VERSION` it stops with `$(error Usage: make bump VERSION=X.Y.Z)`. Otherwise it runs the script with
`uv run --project $(BACKEND) --frozen python`, then `uv --directory $(BACKEND) lock`, then
`$(MAKE) api-types`. Add it to the help text under Setup: `Set the CLI and core version, e.g. VERSION=0.2.0`.

- [ ] **Step 5: Run the tests and try the command**

Run the Step 2 command again, expected PASS. Then with a clean working tree run `make bump VERSION=0.2.0`.
Expected: `git status --short` lists only the three files, `src/backend/uv.lock` and `docs/openapi.json`, and
`uv run pytest -q` in `src/backend` passes. Put exactly those five files back with
`git restore -- <the five paths>`, then run `uv sync --all-extras` in `src/backend`.

- [ ] **Step 6: Commit**

```bash
git add .github/scripts Makefile
git commit -m "build(be): add make bump for the CLI and core version"
```

---

### Task 4: Smoke test of the built packages, on every backend PR

**Files:**
- Create: `.github/scripts/smoke_cli.py`
- Modify: `.github/workflows/ci.yml`, `AGENTS.md` (the job list in "CI")
- Test: `.github/scripts/test_smoke_cli.py`

**Interfaces:**
- Produces: `python .github/scripts/smoke_cli.py DIST --installer {uv,pipx}`, exit 0 when the built CLI works.
- Produces: `find_wheels(dist: Path) -> tuple[Path, Path]` (cli, core), `png_bytes(size: int) -> bytes`,
  `class SmokeError(Exception)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_find_wheels(tmp_path):
    cli = tmp_path / "convertly_cli-1.2.3-py3-none-any.whl"
    core = tmp_path / "convertly_core-1.2.3-py3-none-any.whl"
    cli.touch()
    core.touch()
    (tmp_path / "convertly_cli-1.2.3.tar.gz").touch()
    assert find_wheels(tmp_path) == (cli, core)


def test_find_wheels_refuses_leftovers(tmp_path):
    for version in ("1.2.3", "1.2.4"):
        (tmp_path / f"convertly_cli-{version}-py3-none-any.whl").touch()
        (tmp_path / f"convertly_core-{version}-py3-none-any.whl").touch()
    with pytest.raises(SmokeError, match="exactly one"):
        find_wheels(tmp_path)


def test_png_bytes_is_a_png():
    data = png_bytes(64)
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert data[16:24] == (64).to_bytes(4) * 2
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --project src/backend --frozen pytest .github/scripts/test_smoke_cli.py -q -p no:cacheprovider`
Expected: FAIL, no module `smoke_cli`

- [ ] **Step 3: Implement `smoke_cli.py`**

`png_bytes` writes an RGB gradient with `zlib` and `struct`. The script works in one temporary folder, which
is also the working directory of every command, and passes both wheels by path, so PyPI's copy of the same
version is never used:

| Installer | Command | Environment, inside the temporary folder |
|:--|:--|:--|
| uv | `uv tool install --python 3.14 CLI_WHEEL --with CORE_WHEEL` | `UV_TOOL_DIR`, `UV_TOOL_BIN_DIR` |
| pipx | `uvx pipx@1.21.5 install --python PATH --preinstall CORE_WHEEL CLI_WHEEL`, `PATH` from `uv python find 3.14` after `uv python install 3.14` | `PIPX_HOME`, `PIPX_BIN_DIR` |

Then it runs the installed command by absolute path and raises `SmokeError` with the output unless:

1. `convertly --version` prints the version in the wheel's file name;
2. `convertly doctor --strict` exits 0;
3. `convertly convert in.png -t jpg` creates a file that starts with `FF D8 FF`;
4. `convertly convert in.png -t webp` creates a file with `RIFF` at 0 and `WEBP` at 8;
5. the `direct_url.json` of `convertly_core` in the environment names `CORE_WHEEL`.

- [ ] **Step 4: Run it for real**

In `src/backend`: `uv build --package convertly-core -o DIST` and the same for `convertly-cli`, with `DIST` a
new temporary folder. Then run the script with `--installer uv` and with `--installer pipx`.
Expected: exit 0 twice. To prove it catches the original bug, change the dependency to
`convertly-core==0.1.0`, build into another folder and run it: expected exit 1 at check 2. Undo the change.

- [ ] **Step 5: Add the CI job**

In `ci.yml`, after `be-test`: job `be-package`, name `"[BE] Package"`, `needs: changes`, same `if:` as
`be-lint`. Steps: checkout, setup-uv (same pins and cache as its neighbours), the two `uv build` commands into
`${{ runner.temp }}/dist`, then the script once per installer with `uv run --no-project --python 3.14 python`.
In the `docs` filter nothing changes: it already covers `.github/scripts/**`. Add `.github/scripts/**` to the
`backend` filter. Add the job to the list in `AGENTS.md`.

- [ ] **Step 6: Run the script tests and commit**

Run: `make docs-check`, expected PASS.

```bash
git add .github AGENTS.md
git commit -m "ci(be): install the built CLI and convert a file on every PR"
```

---

### Task 5: Release workflow

**Files:**
- Create: `.github/workflows/release.yml`

**Interfaces:**
- Consumes: `bump_version.py --check TAG` (Task 3), `smoke_cli.py DIST --installer NAME` (Task 4).

- [ ] **Step 1: Write the workflow**

Triggers: `push` with `tags: ["v*"]`, and `workflow_dispatch`. Top level: `permissions: contents: read`,
`concurrency` group `release-${{ github.ref }}` with `cancel-in-progress: false`. Use the checkout and
setup-uv pins of `ci.yml`, with `enable-cache: false`, so a poisoned cache cannot reach a release, plus:

- `actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2`
- `actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333 # v8.0.2`

| Job | `needs` | Content |
|:--|:--|:--|
| `verify` | | checkout with `fetch-depth: 0`; on a push: `bump_version.py --check "$GITHUB_REF_NAME"` and `git merge-base --is-ancestor "$GITHUB_SHA" origin/master`; always: `uv sync --locked --all-extras` and `uv run pytest` in `src/backend` |
| `build` | `verify` | `uv build --package` for core and cli into one folder; upload it as artifact `dist`, `if-no-files-found: error` |
| `smoke` | `build` | matrix `ubuntu-latest`, `windows-latest`, `macos-latest`, `fail-fast: false`; download `dist`; the smoke script with uv, then with pipx |
| `publish-core` | `smoke` | environment `pypi-core`, `id-token: write`; download `dist`; `uv publish --trusted-publishing always --check-url https://pypi.org/simple/ dist/convertly_core-*` |
| `publish-cli` | `publish-core` | the same with environment `pypi-cli` and `dist/convertly_cli-*` |
| `release` | `publish-cli` | `contents: write`, `GH_TOKEN: ${{ github.token }}`; download `dist`; create the release |

The last three jobs have `if: github.event_name == 'push'`, so a manual run never publishes, even when it is
started on a tag. Pass the tag to scripts through `$GITHUB_REF_NAME`, never through `${{ }}` inside `run:`.

The release step succeeds when the release already exists (`gh release view`), so a failed run can be
repeated. Otherwise it runs `gh release create "$GITHUB_REF_NAME" dist/* --repo "$GITHUB_REPOSITORY"
--verify-tag --generate-notes --notes "$NOTES"`, where `NOTES` is an `## Install` section with the uv, pipx and
pip commands; GitHub puts the generated notes after it.

- [ ] **Step 2: Lint it**

Run: `uvx --from actionlint-py actionlint .github/workflows/release.yml .github/workflows/ci.yml`
Expected: no output, exit 0

- [ ] **Step 3: Check the guards locally**

Run: `uv run --no-project --python 3.14 python .github/scripts/bump_version.py --check v0.1.0`, expected
exit 0, and the same with `v0.2.0`, expected exit 1. The whole workflow can only be rehearsed after the merge,
because GitHub offers a manual run only for workflows on the default branch.

- [ ] **Step 4: Commit**

```bash
git add .github/workflows/release.yml
git commit -m "ci(be): publish the CLI to PyPI and GitHub Releases from a tag"
```

---

### Task 6: Docs

**Files:**
- Create: `docs/howto/release.md`
- Modify: `README.md`, `docs/cli/README.md`, `docs/cli/doctor.md`, `AGENTS.md`, the spec, this plan

- [ ] **Step 1: Installing**

- `README.md`: a short "Install the CLI" section before "Get started", with `uv tool install convertly-cli` and
  a link to the CLI guide. "Get started" is then about the web app and development.
- `docs/cli/README.md`, "Install": uv first (it downloads Python 3.14 when missing), then pipx and pip (they
  need Python 3.14), then `convertly completion install`. Upgrade commands: `uv tool upgrade convertly-cli`,
  `pipx upgrade convertly-cli`, `python -m pip install --upgrade convertly-cli`. Uninstall: first
  `convertly completion uninstall`, then the tool's own uninstall command. One line warns that `convertly` on
  PyPI is a different tool. `make install-cli` moves to a "From a clone" subsection.
- Until the first release exists, both pages say that it is the first release that makes these commands work.
- `docs/cli/doctor.md`: the start-up error text as Task 1 left it, and that the hint depends on the install.

- [ ] **Step 2: Releasing**

`docs/howto/release.md`, Status `Planned`, with the docs header and empty dates: the one-time setup from the
spec (accounts, the two pending publishers with their exact values, the two environments limited to `v*`),
the agreement of every contributor to MIT, the rehearsal (Actions, Release, Run workflow), a release
(`make bump`, PR, merge, `git tag vX.Y.Z` on the merge commit, `git push origin vX.Y.Z`), what to do when a job
fails (run it again), how to yank a broken version, and the check after the first release. Link it from the
tables in `README.md` and from `docs/howto/development.md`.

- [ ] **Step 3: Project rules**

`AGENTS.md`: `make bump` in the command table; a "Releases" paragraph under "Commits and PRs" that says the
version changes only through `make bump` and that a new converter's Python library goes into an extra included
in `all`. Set the spec and this plan to `Done`.

- [ ] **Step 4: Check everything and commit**

Run: `make check`
Expected: every step passes

```bash
git add README.md AGENTS.md docs
git commit -m "docs: explain installing and releasing the CLI"
```

---

## After the merge (a maintainer, by hand)

1. Every contributor agrees to MIT.
2. The one-time setup from `docs/howto/release.md`.
3. A manual run of the Release workflow passes.
4. `make bump VERSION=0.2.0`, PR, merge, push the tag `v0.2.0`.
5. Install from PyPI on a machine without the repository, convert a file, then set `docs/howto/release.md` to
   `Current` and remove the "first release" note from the install pages.
