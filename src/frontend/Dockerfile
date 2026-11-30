# Stages: deps -> dev (Vite with HMR, used by docker-compose.yml)
#                -> build -> final nginx static server (the default target, used in prod and CI).
FROM oven/bun:1 AS deps
WORKDIR /app
COPY package.json bun.lock ./
RUN bun install --frozen-lockfile

# Dev server on port 80, so the edge nginx reaches it as frontend:80 in both modes and the
# HMR websocket uses the same port as the page. Compose Watch syncs source changes into /app.
FROM deps AS dev
COPY . .
EXPOSE 80
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD ["bun", "-e", "fetch('http://127.0.0.1/').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"]
CMD ["bun", "run", "dev", "--host", "0.0.0.0", "--port", "80", "--strictPort"]

FROM deps AS build
COPY . .
RUN bun run build

FROM nginx:alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1/ || exit 1
