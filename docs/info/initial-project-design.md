# Convertly: Design

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Outdated | 2026-12-01 | 2026-12-09 | [Denys Shevchenko](https://github.com/LilConsul) |

What Convertly is, what it will and will not do, and how we plan to build it. Written for the Python in the Enterprise course project.
For how the conversion engine looks in code today, see [Core architecture](core-architecture.md).

> [!WARNING]
> This is the original plan, kept for its reasoning. The built system differs: the queue is Redis with taskiq, not RabbitMQ, and uploads are kept until `FILE_TTL_SECONDS`, not deleted after the response. For what runs today, see [Redis keys](redis-keys.md) and the API and worker epic (#44).

## Contents

1. [Intent](#1-intent)
2. [Goals](#2-goals)
3. [Non-goals](#3-non-goals)
4. [Supported formats (tiers)](#4-supported-formats-tiers)
5. [Features](#5-features)
6. [Interfaces](#6-interfaces)
7. [Testing](#7-testing)
8. [Additional goals](#8-additional-goals)

---

## 1. Intent

Convertly is a file format converter written in Python. All conversion logic lives in **one shared core**, used by two interfaces: a **command-line tool** and a **web application** (FastAPI backend with a simple frontend). A format added once is available in both.

```mermaid
flowchart LR
    cli["<b>CLI</b><br/><small>convertly command</small>"]
    web["<b>Web app</b><br/><small>FastAPI + frontend</small>"]
    core["<b>Shared core</b><br/><small>all conversion logic</small>"]
    tools["<b>Libraries & tools</b><br/><small>Pillow · pandas · pikepdf · pandoc · ffmpeg</small>"]

    cli --> core
    web --> core
    core --> tools
```

It handles many kinds of files (images, video, documents, PDF) and has two features most converters lack:

1. **Smart WebP output.** Instead of a default quality setting, Convertly searches for the smallest WebP that still looks like the original, and reports the savings.
2. **PDF conversion that includes encrypted PDFs**, where the user supplies the password, with a way to check that the converted result is faithful to the original.

> [!NOTE]
> **Why this project:** it is bounded enough for a four-person course team to finish, has a clear structure (one core, two interfaces), and gives measurable results (file-size savings, conversion fidelity) to present.

## 2. Goals

- [ ] One conversion core with no logic duplicated between the CLI and the web app.
- [ ] Broad format support, delivered in tiers (see [section 4](#4-supported-formats-tiers)).
- [ ] A WebP optimizer that measurably beats default WebP settings on size at comparable quality.
- [ ] PDF to images, text and Markdown, including password-protected PDFs.
- [ ] A fidelity check for PDF to Markdown, so we can say how close the result is.
- [ ] Adding a format means adding one self-contained piece of the core, with no changes to CLI or API code.
- [ ] Automated tests, with the core tested thoroughly and the interfaces tested lightly.

## 3. Non-goals

- 🚫 **Password cracking or guessing.** The user supplies the password, or the PDF must open without one.
- 🚫 **Perfect fidelity for every document conversion.** Complex layouts will be best-effort.
- 🚫 **User accounts, permanent file storage, or cloud hosting.**

## 4. Supported formats (tiers)

Support is delivered in tiers, so the project is useful early and can grow.

| Tier | Category  | Examples                            | Likely tooling       |
| :--: | --------- | ----------------------------------- | -------------------- |
|  1   | Images    | PNG, JPG, WEBP, GIF, BMP, TIFF      | Pillow               |
|  1   | Data      | CSV, JSON, XLSX                     | pandas / openpyxl    |
|  2   | PDF       | PDF to PNG/JPG/WEBP, text, Markdown | pikepdf, pdf2image   |
|  2   | Documents | DOCX, HTML, Markdown, TXT, ODT      | pandoc / LibreOffice |
|  3   | Video     | MP4, WEBM, MKV, GIF from video      | ffmpeg               |
|  3   | Audio     | MP3, WAV, OGG, FLAC                 | ffmpeg               |

> [!IMPORTANT]
> Video, audio and some document conversions rely on external programs (ffmpeg, pandoc, LibreOffice). Convertly checks at startup which are installed and lists only the conversions that will actually work.

## 5. Features

### 5.1 Image conversion

Convert between raster formats with options for quality, metadata stripping (on by default) and optional resizing.

### 5.2 WebP optimizer

The goal is to find the **lowest quality setting that still looks essentially the same as the original**.

1. **Measure "looks the same" with a number.** Compare the original with the decoded WebP using a perceptual similarity score (SSIM, 0 to 1, where 1 is identical). Above about **0.97** is normally indistinguishable to the eye. The threshold is a user option with a default tuned on sample images.
2. **Search for the quality.** Quality and file size move in one direction together (lower quality, smaller file, lower score), so we binary search the 1 to 100 range: encode, score, and move toward the lowest quality that still passes. This takes about **7 encodes instead of 100**.
3. **Try lossless too.** Screenshots and logos are often smaller as lossless WebP, photos as lossy. Encode both and keep the smaller file.
4. **Target size mode.** Optionally the user gives a size budget (for example 200 KB), and the search finds the best quality that fits.
5. **Details.** Use the best compression method for the final encode, strip metadata, handle transparency, and keep animated WebP animated.
6. **Report.** Print or return original size, new size, percent saved, mode and quality chosen.

```mermaid
flowchart TD
    start(["Input image"]) --> search["Binary search quality 1–100<br/><small>encode → decode → SSIM</small>"]
    search --> pass{"SSIM ≥ threshold?"}
    pass -- yes --> lower["Try lower quality"] --> search
    pass -- no --> higher["Try higher quality"] --> search
    search -- converged --> lossy["Best lossy WebP"]
    start --> lossless["Lossless WebP"]
    lossy --> pick{"Keep the smaller file"}
    lossless --> pick
    pick --> report(["Output + report<br/><small>sizes · % saved · mode · quality</small>"])
```

> [!TIP]
> **Proof it works:** a benchmark compares our output with default WebP settings on a set of sample images (size and score for each). The headline result is *"X% smaller at the same visual quality"*.

### 5.3 PDF conversion

- **PDF to images:** one image per page, in any supported image format. WebP output goes through the optimizer. Multiple pages are returned as a zip.
- **PDF to text and Markdown:** extraction that keeps headings, paragraphs, lists and, where possible, tables.
- **Encrypted PDFs:** accepts a password. Also handles PDFs that open without a password but have print/copy restrictions. A wrong or missing password gives a clear error.

### 5.4 Checking that the Markdown "kinda looks the same"

A PDF has no real structure, only positioned text, so a perfect check is impossible. We combine several cheap checks that together give a confidence score:

| # | Check | What it does | What it catches |
| :-: | --- | --- | --- |
| 1 | **Text similarity** ⭐ | Extract raw text from the PDF and plain text from the Markdown, normalize both (whitespace, case, hyphenation), compute a similarity ratio. | Missing or garbled content. *The most important check.* |
| 2 | **Structure** | Compare counts: words, paragraphs, headings, lists, tables, images. | Large gaps, e.g. a PDF with 5 tables producing 0. |
| 3 | **Order** | Confirm the text appears in the same sequence. | Multi-column pages read in the wrong order. |
| 4 | **Visual** *(optional)* | Render the PDF page and the Markdown (through HTML) to images, compare with SSIM. Coarse, because layouts legitimately differ. | Large problems like missing pages or blocks. |

The output is a short report per document, for example:

```text
text match 96%, structure OK, 1 table not detected
```

> [!WARNING]
> It is a similarity estimate, not a guarantee, and the report says so.

The same text-similarity check can be reused for other document conversions (DOCX to HTML, for example).

## 6. Interfaces

### CLI

```bash
convertly photo.png --to webp                    # optimized WebP, prints savings
convertly photo.png --to webp --target-size 200KB
convertly scan.pdf --to md --password "..."      # Markdown plus fidelity report
convertly formats                                # list supported conversions
```

Output goes next to the input unless `-o` is given. Failures return a non-zero exit code and a one-line error.

### Web app

- A page for **drag-and-drop upload**, a target-format dropdown filtered by file type, an optional password field, and a download button with the size or fidelity report.
- The backend lists supported conversions and runs them through the same core as the CLI, so **the dropdown always matches what really works**.
- Upload size limits and content-based type checks. Uploaded files are processed in temporary storage and **deleted after the response**.

## 7. Testing

| Area | What we test |
| --- | --- |
| Core conversions | Small sample files for each supported format. |
| WebP optimizer | Output passes the threshold, lossy/lossless selection, target-size mode. |
| PDF | Encrypted files: correct, wrong and missing password. |
| Fidelity checks | PDFs with known content. |
| CLI and API | Light tests to confirm they call the core correctly. |

## 8. Additional goals

Beyond the core scope, if time allows.

### Background jobs with a RabbitMQ queue

Instead of converting inside the web request, the API validates the upload, stores it temporarily, publishes a job to RabbitMQ, and returns a job ID. Worker processes take jobs from the queue and run the shared core, and can be scaled independently, which matters for slow work like video.

```mermaid
sequenceDiagram
    participant FE as Frontend
    participant API as API
    participant Q as RabbitMQ
    participant W as Worker

    FE->>API: Upload file
    API->>API: Validate + store temporarily
    API->>Q: Publish job
    API-->>FE: Job ID
    Q->>W: Deliver job
    W->>W: Run shared core
    loop Poll
        FE->>API: Job status?
        API-->>FE: queued / running / done / failed
    end
    FE->>API: Download result
```

- The frontend polls the job status (queued, running, done, failed) and shows a download button when the result is ready.
- Results are deleted after download or after an expiry time.
- Failed jobs report a clear error, and crashed jobs are retried a limited number of times.
- The CLI stays synchronous.
- Job-flow tests (submit, process, status, download, expiry, retry) come with it.

### More ideas

- 📦 Installable as a Python tool (`pip install` or `pipx install`), giving a `convertly` command anywhere.
- 🐳 Docker image and Docker Compose to start the web app in one command (including the workers and RabbitMQ if the queue is built).
- 🗂️ Batch conversion: whole folders from the CLI, multi-file or zip upload in the web app (one job per file).
- ⚡ Live progress updates (WebSocket or server-sent events) instead of polling.
- 🚦 Job priorities or separate queues for fast jobs (images) and slow jobs (video).
- 📄 PDF to DOCX.
- 👁️ Better perceptual metrics for the WebP search (SSIMULACRA2 or Butteraugli).
- 📖 Clear README with the benchmark results and usage examples.
