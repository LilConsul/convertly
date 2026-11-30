# Vite dev server with HMR for the dev stack (docker-compose.yml). In prod there is no frontend
# container: the edge nginx (src/nginx/Dockerfile) builds this app and serves the static files.
FROM oven/bun:1 AS deps
WORKDIR /app
COPY package.json bun.lock ./
RUN bun install --frozen-lockfile

# Port 80, so the edge nginx reaches it as frontend:80 and the HMR websocket uses the same port as
# the page. Compose Watch syncs source changes into /app.
FROM deps AS dev
COPY . .
EXPOSE 80
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD ["bun", "-e", "fetch('http://127.0.0.1/').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"]
CMD ["bun", "run", "dev", "--host", "0.0.0.0", "--port", "80", "--strictPort"]
