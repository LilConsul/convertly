# Edge nginx: the only service published on the host.
#   /api/ -> api (FastAPI), in both stacks
#   /     -> dev stage:  proxied to the Vite dev server (docker-compose.yml)
#            prod stage: the frontend's static build, served directly (docker-compose.prod.yml)
# The prod stage builds the frontend from the `frontend` build context (src/frontend), which
# docker-compose.prod.yml and CI pass as an additional context.

FROM nginx:alpine AS base
# The official image renders /etc/nginx/templates/*.template with envsubst at startup.
# Only CLIENT_MAX_BODY_SIZE is substituted, so nginx variables like $host stay intact.
ENV NGINX_ENVSUBST_FILTER=^CLIENT_MAX_BODY_SIZE$
COPY --chmod=755 10-client-max-body-size.envsh /docker-entrypoint.d/
COPY default.conf.template /etc/nginx/templates/default.conf.template
EXPOSE 80
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1/nginx-health || exit 1

FROM base AS dev
COPY frontend-dev.conf /etc/nginx/snippets/frontend.conf

FROM oven/bun:1 AS frontend-build
WORKDIR /app
COPY --from=frontend package.json bun.lock ./
RUN bun install --frozen-lockfile
COPY --from=frontend . .
RUN bun run build

# Last stage, so it is the default target (prod and CI).
FROM base AS prod
COPY frontend-static.conf /etc/nginx/snippets/frontend.conf
COPY --from=frontend-build /app/dist /usr/share/nginx/html
