# Edge nginx: the only service published on the host.
#   /api/ -> api (FastAPI), in both stacks
#   /     -> dev stage:  proxied to the Vite dev server (docker-compose.yml)
#            prod stage: the frontend's static build, served directly (docker-compose.prod.yml)
# The prod stage also terminates TLS (https.conf.template); its port 80 only redirects.
# The prod stage builds the frontend from the `frontend` build context (src/frontend), which
# docker-compose.prod.yml and CI pass as an additional context.

FROM nginx:alpine AS base
# The official image renders every /etc/nginx/templates/**/*.template with envsubst at startup,
# into /etc/nginx/conf.d (subdirectories kept). conf.d/*.conf is included at http level;
# conf.d/snippets/ is not, it holds the API locations the server blocks include.
# Only the listed variables are substituted, so nginx variables like $host stay intact.
ENV NGINX_ENVSUBST_FILTER=^(CLIENT_MAX_BODY_SIZE|NGINX_API_RATE|NGINX_API_BURST|NGINX_API_CONN|ERROR_DOCS_URL)$
COPY --chmod=755 10-client-max-body-size.envsh 15-rate-limits.envsh /docker-entrypoint.d/
# The stock default server would also listen on port 80.
RUN rm /etc/nginx/conf.d/default.conf
COPY templates/ /etc/nginx/templates/
COPY proxy-headers.conf /etc/nginx/snippets/proxy-headers.conf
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
# TLS: port 80 only redirects (and serves ACME + health); 443 serves the app.
RUN rm /etc/nginx/templates/http.conf.template
COPY https.conf.template /etc/nginx/templates/https.conf.template
COPY hsts.conf /etc/nginx/snippets/hsts.conf
EXPOSE 443
COPY frontend-static.conf /etc/nginx/snippets/frontend.conf
COPY --from=frontend-build /app/dist /usr/share/nginx/html
