# Who did what

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-22 | 2026-12-22 | [Denys Shevchenko](https://github.com/LilConsul) |

convertly was built by four people. This page says what each of them was responsible for.

| Person | GitHub | Responsible for |
|:--|:--|:--|
| Denys Shevchenko | [@LilConsul](https://github.com/LilConsul) | Lead developer: core architecture, CLI, code review, releases, repository |
| Yehor Karabanov | [@yehorkarabanov](https://github.com/yehorkarabanov), [@doting212](https://github.com/doting212) | API, workers, scheduler, nginx, monitoring, load testing |
| Valerii Matviiv | [@valmtv](https://github.com/valmtv) | Conversion targets: new formats and converters |
| Michał Rawski | [@Gilgamesh15](https://github.com/Gilgamesh15) | The original idea, frontend |

## Denys Shevchenko

Denys led the development: designed the project, planned the backend work and reviewed the team's code.

- **Core architecture.** Designed and built the conversion engine that the CLI, the API and the workers
  share: format detection, the converter framework, the registry and typed options
  ([#21](https://github.com/LilConsul/convertly/pull/21)). Described it in
  [Core architecture](core-architecture.md) and [How to extend the core](../howto/extend-core.md).
- **Project design.** Turned Michał's idea into a design: wrote the [initial project design](initial-project-design.md), the
  [Redis key map](redis-keys.md) and the plan for the API and workers.
- **Backend plan in issues.** Opened 40 backend issues. 33 of them lay out the whole plan of what to build: three epics
  with 30 sub-issues, for the conversion targets ([#22](https://github.com/LilConsul/convertly/issues/22), 15),
  the CLI ([#38](https://github.com/LilConsul/convertly/issues/38), 5) and the API and workers
  ([#44](https://github.com/LilConsul/convertly/issues/44), 10).
- **CLI.** Built the `convertly` command: single files and whole folders, the wizard, Tab completion,
  the right-click menu on Windows and macOS, links and the clipboard, and the inspection commands.
  The [CLI guide](../cli/README.md) covers all of it.
- **Converters.** Added the WebP optimizer and the video, audio and structured data converters.
- **Code review.** Reviewed the backend and the frontend: 42 pull requests from teammates, with 163 review
  comments left on their code.
- **Releases.** Set up publishing to PyPI and GitHub Releases ([guide](../howto/release.md)) and makes the releases.
- **Repository.** Maintains the repository: CI fixes, dependency updates, documentation rules and issues.
- **Frontend design outline.** Made the first theme and landing page
  ([#68](https://github.com/LilConsul/convertly/pull/68)), the starting point for the web app.
- **Presentation.** Made the project presentation.

## Yehor Karabanov

Yehor turned the conversion engine into a service: built the API and its workers, and everything needed to run,
protect and monitor them.

- **Project setup.** Set up the tooling, the first CI workflow and the API contract
  ([#54](https://github.com/LilConsul/convertly/pull/54)).
- **API.** Built the HTTP API: sessions, uploads, conversions, live progress, batches and zip input,
  rate limits, quotas and share links. Described how the web app uses it in [Browser flow](browser-flow.md).
- **Workers and scheduler.** Built them from Denys's design, with slight modifications: the fast and slow
  queues, fair dispatch, recovery of jobs from dead workers, and the worker sandbox. Later moved the Lua scripts
  into Redis Functions.
- **nginx.** Configured the reverse proxy, including HTTPS and per-IP limits
  ([Deploy with TLS](../howto/deploy-tls.md)).
- **Monitoring.** Added Prometheus metrics, alerts, the Grafana dashboard and JSON logs
  ([Monitoring](../howto/monitoring.md)).
- **Load testing.** Wrote the Locust scenarios that simulate visitors ([Load testing](../howto/load-testing.md)).
- **Converters and CLI.** Added the tabular data converter (CSV, Excel, ODS, Parquet and others) and redesigned
  the output of `convertly doctor`.

## Valerii Matviiv

Valerii extended the existing core architecture with new conversion targets, adding the formats and registering
the converters for them:

- **Images:** more raster formats, such as AVIF, HEIC, ICO, TGA and JPEG 2000
  ([#190](https://github.com/LilConsul/convertly/pull/190)), and SVG to PNG, JPEG, WebP and PDF
  ([#192](https://github.com/LilConsul/convertly/pull/192)).
- **PDF:** encrypted files ([#126](https://github.com/LilConsul/convertly/pull/126)), PDF to images and back
  ([#156](https://github.com/LilConsul/convertly/pull/156)), and PDF to text and Markdown
  ([#176](https://github.com/LilConsul/convertly/pull/176)).
- **Documents:** conversions through pandoc ([#191](https://github.com/LilConsul/convertly/pull/191)).
- **Subtitles:** conversion between subtitle formats ([#173](https://github.com/LilConsul/convertly/pull/173)).
- **Fonts:** desktop and web fonts ([#193](https://github.com/LilConsul/convertly/pull/193)).

He also split the first version of the web app into issues
([#65](https://github.com/LilConsul/convertly/issues/65)).

## Michał Rawski

The idea to create convertly was Michał's; the design of the project was Denys's. Michał built the web app, starting
from Denys's rough design outline:

- **Workspace.** The drop zone and the per-file workspace, where files are uploaded and formats picked
  ([#98](https://github.com/LilConsul/convertly/pull/98),
  [#123](https://github.com/LilConsul/convertly/pull/123)).
- **Conversions.** Live progress, cancelling, and restoring conversions
  ([#132](https://github.com/LilConsul/convertly/pull/132)), and options for each format
  ([#180](https://github.com/LilConsul/convertly/pull/180)).
- **Results.** Download, expiry and deletion ([#179](https://github.com/LilConsul/convertly/pull/179)), and share
  links ([#185](https://github.com/LilConsul/convertly/pull/185)).
- **Service state.** Usage against the limits, the load of the queue, and warnings when some conversions are
  unavailable ([#184](https://github.com/LilConsul/convertly/pull/184),
  [#186](https://github.com/LilConsul/convertly/pull/186),
  [#187](https://github.com/LilConsul/convertly/pull/187)).
- **Visual design.** The final look of the workspace ([#188](https://github.com/LilConsul/convertly/pull/188),
  [#189](https://github.com/LilConsul/convertly/pull/189)).

---

Built in about three weeks, from 30 November to 21 December 2026: 96 commits on `master` and about 89,000 lines of
Python and TypeScript, tests included. 4,550 backend tests and 455 frontend tests pass in CI, and the backend tests
cover 97% of the backend code.

The issue and review numbers come from GitHub on 2026-12-22. The review numbers count inline comments that start a thread on a teammate's
pull request, without replies, comments on his own pull requests, or reviews of Dependabot updates.
