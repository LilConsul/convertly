# Release the CLI

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Planned | 2026-12-15 | 2026-12-15 | [Denys Shevchenko](https://github.com/LilConsul) |

You choose the version and the moment, with `make bump` and `make release`. The second one puts a tag `vX.Y.Z`
on `master`, which publishes `convertly-core` and `convertly-cli` to PyPI and creates the GitHub Release. Everything else is done by [`release.yml`](../../.github/workflows/release.yml). The design is in
[its spec](../superpowers/specs/2026-12-15-cli-release-design.md).

This page is `Planned` until the first release has gone through.

## Once, before the first release

1. **License.** Every contributor agrees to publish the code under the MIT license in
   [`LICENSE`](../../LICENSE).
2. **PyPI account.** Create one on https://pypi.org with two-factor authentication.
3. **Trusted publishers.** On https://pypi.org/manage/account/publishing/ add two pending publishers for
   GitHub. This is what lets the workflow publish without a token.

   | Field             | First            | Second          |
   | ----------------- | ---------------- | --------------- |
   | PyPI project name | `convertly-core` | `convertly-cli` |
   | Owner             | `LilConsul`      | `LilConsul`     |
   | Repository name   | `convertly`      | `convertly`     |
   | Workflow name     | `release.yml`    | `release.yml`   |
   | Environment name  | `pypi-core`      | `pypi-cli`      |

   A pending publisher does not reserve the name, so do this shortly before the first release.
4. **GitHub environments.** In the repository settings, under Environments, create `pypi-core` and
   `pypi-cli`. In each, limit deployments to selected tags with the rule `v*`.
5. **Rehearsal.** In Actions, open Release and choose Run workflow on `master`. It tests, builds and
   installs the packages on Linux, Windows and macOS, and publishes nothing.

## Release a version

1. On a branch from `master`, set the version, then open a PR and merge it. Skip this for the first release,
   0.1.0, which is already in the code.

   ```sh
   make bump VERSION=0.2.0
   ```

   This changes both packages, the CLI's dependency on the core, `uv.lock` and the API schema. Never edit
   these by hand: a test fails when they disagree.
2. Release what is on `master`:

   ```sh
   make release
   ```

   It shows the version and the commit and asks before it tags them. It always takes the newest `master` from
   GitHub, so it works from any branch, and it refuses a version that is already tagged.

3. Follow the Release run in Actions. If it waits for approval, choose Review deployments and approve: once
   for `pypi-core`, once for `pypi-cli`. At the end the version is on PyPI and under Releases, with the list
   of merged PRs.

After the first release, install `convertly-cli` from PyPI on a machine without the repository and convert a
file. Then set this page to `Current` and remove the "first release" notes from `README.md` and
[the CLI guide](../cli/README.md#install).

## When something goes wrong

- **A job failed before publishing.** Nothing is public yet. For a passing problem, choose Re-run failed jobs.
  If the code has to change, delete the tag (`git push --delete origin v0.2.0`), merge the fix and
  run `make release` again.
- **A job failed while publishing.** Choose Re-run failed jobs: files PyPI already has are skipped, and an
  existing GitHub Release is kept.
- **The published version is broken.** PyPI never accepts the same version twice. Yank it on PyPI (project,
  Manage, Releases, Yank), in `convertly-cli` and, if the core is affected, in `convertly-core`. New installs
  then skip it. Fix the problem and release the next version.
