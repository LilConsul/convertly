FROM python:3.15-slim
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

# System converters live only in the worker image. Add them as converters land, e.g.:
# RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libreoffice \
#     && rm -rf /var/lib/apt/lists/*

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app

COPY . .
RUN uv sync --frozen --no-dev --extra worker

ENV PATH="/app/.venv/bin:$PATH"
CMD ["convertly-worker"]
