FROM python:3.14-slim AS pandoc
WORKDIR /build
COPY cli/convertly_cli/install/builds.py cli/convertly_cli/install/pandoc_builds.py convertly_cli/install/
COPY cli/convertly_cli/install/archive.py convertly_cli/install/
RUN python -m convertly_cli.install.archive

# What both queues' images share and no code change touches.
FROM python:3.14-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app

# Fixed UID/GID so the shared storage volume has one owner across the api, worker and scheduler images.
RUN groupadd --gid 10001 convertly \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin convertly \
    && mkdir -p /data && chown 10001:10001 /data

ENV PATH="/app/.venv/bin:$PATH"

# The official static build embeds the templates needed by DOCX and other sandboxed writers.
COPY --from=pandoc /usr/local/bin/pandoc /usr/local/bin/pandoc

# Both queues render SVG with CairoSVG.
RUN apt-get update && apt-get install -y --no-install-recommends libcairo2 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

FROM base AS fast
# System tools of the fast converters go here, before the code, as in `slow-tools`.
COPY . .
RUN uv sync --frozen --no-dev --extra worker
# HOME and bytecode go to the read-only container's tmpfs /tmp (see the compose files).
ENV HOME=/tmp/home PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
CMD ["convertly-worker"]

# The heavy system tools of the long-running converters. A stage without the code, so that a code
# change does not install them again.
FROM base AS slow-tools
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# The slow queue's image: these tools plus everything the fast one has.
FROM slow-tools AS slow
COPY --from=fast /app /app
ENV HOME=/tmp/home PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
CMD ["convertly-worker"]
