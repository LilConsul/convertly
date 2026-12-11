FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app

# Fixed UID/GID so the shared storage volume has one owner across the api, worker and scheduler images.
RUN groupadd --gid 10001 convertly \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin convertly \
    && mkdir -p /data && chown 10001:10001 /data

COPY . .
RUN uv sync --frozen --no-dev --extra scheduler

ENV PATH="/app/.venv/bin:$PATH"
USER 10001:10001
CMD ["convertly-scheduler"]
