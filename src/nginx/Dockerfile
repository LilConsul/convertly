# Edge reverse proxy: the only service published on the host.
# /      -> frontend (Vite dev server in docker-compose.yml, static build in prod)
# /api/  -> api (FastAPI)
FROM nginx:alpine

# The official image renders /etc/nginx/templates/*.template with envsubst at startup.
# Only CLIENT_MAX_BODY_SIZE is substituted, so nginx variables like $host stay intact.
ENV NGINX_ENVSUBST_FILTER=^CLIENT_MAX_BODY_SIZE$
COPY --chmod=755 10-client-max-body-size.envsh /docker-entrypoint.d/
COPY default.conf.template /etc/nginx/templates/default.conf.template

EXPOSE 80
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1/nginx-health || exit 1
