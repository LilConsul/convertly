FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app

COPY . .
RUN uv sync --frozen --no-dev --extra scheduler

ENV PATH="/app/.venv/bin:$PATH"
CMD ["convertly-scheduler"]
