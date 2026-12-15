# Installable CLI: PyPI and GitHub Releases

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-15 | 2026-12-15 | [Denys Shevchenko](https://github.com/LilConsul) |

## Why

The CLI can only be installed from a clone (`make install-cli`). Anyone should be able to install it with
one command, get a working converter without further decisions, and see every version on GitHub.

Installing the wheels outside the repository (tried 2026-12-15) shows what is missing:

- `convertly` starts, but no conversion works: `convertly-cli` depends on plain `convertly-core`, and
  Pillow and numpy are in its `image` extra. `make install-cli` adds `core[all]` itself, which hides this.
- The install hints say `make install-cli`, which such a user does not have.
- With `convertly-core[all]` as the dependency, a PNG converts to JPG right after install. The whole
  environment is about 80 MB.

## Goals

- `uv tool install convertly-cli`, `pipx install convertly-cli` and `pip install convertly-cli` each give a
  working `convertly` command, with every Python library the converters need.
- Pushing a version tag publishes to PyPI and creates a GitHub Release, with no other manual step.
- A package that cannot convert a file is never published.

Non-goals: publishing the API, worker or scheduler; standalone executables, winget or Homebrew; Python
versions older than 3.14; installing system programs. No converter needs one today. When one needs ffmpeg
or LibreOffice, the CLI shows the install command for the user's system, as `Program.install` already allows.

Anti-goals: an install that succeeds but asks for more packages; a PyPI token stored in GitHub.

## Approaches

1. **PyPI plus GitHub Releases, from one tag** (picked). The shortest install command, normal upgrades, and
   one upload serves uv, pipx and pip. Needs a PyPI account and a one-time setup.
2. GitHub Releases only. No PyPI account, but long install URLs, no simple upgrade, and pip cannot find
   `convertly-core` by itself because there are two packages.
3. One merged package on PyPI. A single upload, but it needs a build step that folds `core` into `cli`, and
   the released package would differ from the one we develop and test.

## Design

### Packages

- Two distributions: `convertly-cli` (the one users install) and `convertly-core`. The name `convertly` on
  PyPI belongs to an unrelated tool, so the docs always say `convertly-cli`. The command stays `convertly`.
- `convertly-cli` depends on `convertly-core[all]==<same version>`. A new converter's Python libraries go
  into an extra included in `all`, so they reach users without a change in the CLI.
- Both require Python `>=3.14`; the services and the workspace stay on `==3.14.*`. uv ignores an upper bound
  and installed the CLI on 3.15 anyway (found in review), so the smoke test runs on 3.14 and 3.15 instead.
  A later Python that the pinned libraries do not support yet needs a new release.
- Both get PyPI metadata: a short README with absolute links, MIT license, project URLs, classifiers.
- `make install-cli` drops its own `[all]`, so a development install takes the same dependencies.

### License

MIT, as a root `LICENSE`, copied into `cli/` and `core/` because a package can only ship files from its own
folder. **Every contributor has to agree before the first release.**

### Version

- `core` and `cli` always share one version. Tag `vX.Y.Z` releases version `X.Y.Z`; the first is `v0.2.0`.
- `make bump VERSION=X.Y.Z` sets both `pyproject.toml` versions, the exact `convertly-core` dependency and
  `convertly_core.__version__`, then refreshes `uv.lock` and the API schema, which contains the version.
- `__version__` stays a literal, because Tab completion reads it on its fast path. A test checks that all
  these places agree.

### Releasing

1. `make bump VERSION=0.2.0`, open a PR, merge it.
2. `make release`: it tags the newest `master` with the version in its code, after asking.

`.github/workflows/release.yml` runs on `v*` tags. Each job needs the one before it:

| Job | What it does |
|:--|:--|
| verify | the tag matches the package version and its commit is on `master`; backend tests pass |
| build | wheel and sdist of both packages, kept as one artifact that all later jobs use |
| smoke | on Linux, Windows and macOS: install the built wheels with `uv tool` and with pipx, on Python 3.14 and 3.15, away from the checkout, then convert a PNG to JPG and to WebP and run `convertly doctor --strict` |
| publish core | uploads `convertly-core` to PyPI |
| publish cli | uploads `convertly-cli` to PyPI |
| release | creates the GitHub Release: notes generated from merged PRs, install commands, the built files |

- A manual run (`workflow_dispatch`) stops after smoke, as a rehearsal that publishes nothing.
- A failed run can be repeated: upload skips files PyPI already has. A published version cannot be
  replaced, so a broken one is yanked on PyPI and fixed by the next version.
- `uv publish` uploads attestations but does not create them, so `astral-sh/attest-action` signs the files
  first. PyPI then shows which commit and workflow run a file comes from. 0.1.0 was published without this step.
- Publishing uses PyPI trusted publishing (OIDC). Only the publish jobs get `id-token: write`, and only the
  release job gets `contents: write`.
- `ci.yml` gets `[BE] Package`: the build and the Linux smoke check on backend PRs, so a missing dependency
  shows up in the PR that causes it.

### Install hints

The "missing package" hints in core, `doctor` and the start-up error come from one standard-library-only
function, since the start-up error appears exactly when other packages are missing:

| Installed as | Hint |
|:--|:--|
| editable or `uv sync` checkout | `make install-cli, or uv sync in src/backend` (as today) |
| uv tool (`uv-receipt.toml` in the environment) | `uv tool install --reinstall convertly-cli` |
| pipx (`pipx_metadata.json` in the environment) | `pipx reinstall convertly-cli` |
| anything else | `python -m pip install --force-reinstall convertly-cli` |

### Docs

- `README.md` and `docs/cli/README.md` lead with `uv tool install convertly-cli`, because uv downloads
  Python when it is missing; pipx and pip follow, with the note that they need Python 3.14 or newer.
- They also cover upgrading and uninstalling. Uninstalling starts with `convertly completion uninstall`,
  which `make uninstall-cli` does for a development install.
- A new `docs/howto/release.md` covers releasing, yanking and the one-time setup.

### One-time setup (by hand)

1. A maintainer creates a PyPI account with two-factor authentication.
2. On PyPI they add a pending trusted publisher for each package: repository `LilConsul/convertly`, workflow
   `release.yml`, environment `pypi-core` for `convertly-core` and `pypi-cli` for `convertly-cli`.
3. In GitHub they create these two environments, limited to `v*` tags.

The names were free on 2026-12-15, and a pending publisher does not reserve them: do this shortly before the
first release.

## Testing

- Unit tests: each row of the hint table, version agreement, identical license copies.
- The smoke job is the end-to-end test. A manual run has to pass before the first tag.
- After the first release: install from PyPI on a machine without the repository and convert a file.

## Left to the builder

How `make bump` is written, the wording of the package READMEs, the classifiers, and which pinned actions the
workflow uses. The separate right-click work is independent: whichever lands second updates the uninstall
steps for the other.
