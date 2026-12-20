# Project presentation

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Done | 2026-12-20 | 2026-12-20 | [Denys Shevchenko](https://github.com/LilConsul) |

A 10 to 15 minute talk in English about convertly for a technical audience, with two live demos.

## Why

Show engineers how convertly is built and that it works: one conversion engine with two users, and
that anyone can install it from the documentation alone, which is a project requirement.

## Goals and limits

- Every architecture claim is followed by a demo of it.
- Diagrams carry the architecture; slides hold few words, the details go into the speaker notes.
- Not a feature list, not a tour of every Redis key, and no number that the repository does not back.
- Nothing in the CLI demo that the version on PyPI cannot do.

## Approaches

- **A. One engine, two users (picked).** Follow the architecture, with each demo right after its part.
  Costs two switches between slides and a terminal.
- **B. The path of one file.** The liveliest story, but adding a converter, the right-click menu and
  the docs do not fit into it.
- **C. Demo first, then how it works.** A strong start, but a demo that fails hurts the whole talk.

## Slides

| # | Slide | Shows | Speaker | Min |
|:--|:--|:--|:--|:--|
| 1 | Title | convertly, one line, the four authors, QR codes to PyPI and GitHub | Denys | 0.3 |
| 2 | One engine, two users | Diagram: core, used by the CLI and by the API and its workers | Denys | 1 |
| 3 | Inside the core | Diagram: file, detect, registry, converter, result; 44 formats, 391 pairs | Denys | 1 |
| 4 | Add a converter | The `MarkdownConverter` example; its field becomes a CLI flag and an API option | Denys | 1 |
| 5 | A CLI that thinks | PyPI, wizard, right-click menu, fast Tab, WebP optimizer | Denys | 1 |
|  | **Demo: CLI** |  | Denys | 2.5 |
| 6 | Behind the API | Diagram: nginx, API, Redis, scheduler, workers; the API never converts | Yehor | 1 |
| 7 | Life of a job | Fast and slow queues, fair dispatch, a dead worker's job goes back | Yehor | 1 |
| 8 | 33 kinds of Redis keys | A map by group: sessions, files, conversions, queues, batches, events | Yehor | 0.5 |
| 9 | Metrics you can trust | A metric changes in the same Redis function as the state; Prometheus, Grafana, 8 alerts, Locust | Yehor | 1 |
|  | **Demo: API** |  | Yehor | 2.5 |
| 10 | Built to last | Backend tests, CI, generated docs, installable from the docs alone; then questions | Denys | 0.5 |

Section dividers open each part, without a number in the table. Each has a title and one line that says
the minimum, and takes a few seconds:

| Before slide | Title | Line |
|:--|:--|:--|
| 2 | The Core and Its Architecture | One engine that does every conversion |
| 5 | The CLI | The engine on your own machine |
| 6 | The API and Its Workers | The same engine as a service |
| 9 | Metrics and Monitoring | What the service is doing right now |

About 13 to 14 minutes with the dividers. When time is short, skip slide 8. Backup slides after the last one hold the GIFs from
`docs/cli/img/`, for when a live demo fails.

## Demos

**CLI (Denys):** open the README, copy `uv tool install convertly-cli`, convert one image, convert a
folder, run the wizard, right-click a file in Explorer. Video only with ffmpeg downloaded beforehand.

**API (Yehor):** the stack already runs with the `monitoring` and `loadtest` profiles. Convert a file
in the web app, show the same routes in `/api/docs`, then Grafana with live load.

### Before the talk

Checked on 2026-12-20 by following the README in an isolated folder and a fresh clone, on Windows:

- **Release a new CLI version.** `uv tool install convertly-cli` works, but installs 0.2.1, which converts
  images only. Video, audio, PDF, subtitles, structured data, `clip` and `install` are documented and
  on `master`, 21 commits after 0.2.1, but not on PyPI. Without a release the CLI demo stays on images.
- Build the Docker images on the demo machine the day before: this check reused cached layers.

## How it is made

- Claude Slides, downloadable as PowerPoint or PDF; diagrams are drawn on the slides, not pasted pictures.
- Speaker notes in English on every slide.
- Yehor's name is spelled as on his docs pages. The split of slides between speakers is a proposal.
- Left to the builder: colours, fonts and layout, starting from the convertly logo.
