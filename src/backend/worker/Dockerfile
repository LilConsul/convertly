FROM python:3.14-slim AS fast
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

# System converters live only in the worker image. Add them as converters land, e.g.:
# RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libreoffice \
#     && rm -rf /var/lib/apt/lists/*

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app

# Fixed UID/GID so the shared storage volume has one owner across the api, worker and scheduler images.
RUN groupadd --gid 10001 convertly \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin convertly \
    && mkdir -p /data && chown 10001:10001 /data

COPY . .
RUN uv sync --frozen --no-dev --extra worker

ENV PATH="/app/.venv/bin:$PATH"
# HOME and bytecode go to the read-only container's tmpfs /tmp (see the compose files).
ENV HOME=/tmp/home PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
CMD ["convertly-worker"]

# The slow queue's image: the fast one plus the heavy system tools of long-running converters.
FROM fast AS slow
# No slow converter exists yet. Add its tools here (switch to `USER root` for the install and back to
# `USER 10001:10001` afterwards), e.g.:
# RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libreoffice \
#     && rm -rf /var/lib/apt/lists/*
