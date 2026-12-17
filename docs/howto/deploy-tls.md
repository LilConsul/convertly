# Deploy with TLS

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Current | 2026-12-11 | 2026-12-17 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

The production stack (`docker-compose.prod.yml`) serves HTTPS with HTTP/2 on port 443. Port 80
only answers `/nginx-health`, the ACME challenge under `/.well-known/acme-challenge/` and a
`301` redirect to `https://` for everything else. TLS is 1.2 and 1.3 (Mozilla intermediate
profile), and every HTTPS response carries `Strict-Transport-Security: max-age=31536000`.

Compose refuses to start the stack unless two host paths are set, in the shell or the root `.env`:

| Variable | Meaning |
|:--|:--|
| `TLS_CERT_FILE` | certificate, full chain (`fullchain.pem`) |
| `TLS_KEY_FILE` | private key |

Both are mounted read-only into nginx at `/etc/nginx/tls/cert.pem` and `/etc/nginx/tls/key.pem`.
Never commit them or bake them into an image. Without them,
`docker compose -f docker-compose.prod.yml up` stops with `Set TLS_CERT_FILE ...`.

Production Compose also requires `SESSION_SECRET` for signing and `JOB_SECRET_KEY` for queued
passwords. Generate a distinct value for each with `openssl rand -hex 32` and set both in the root
`.env`. The API uses both keys. The workers receive only the job key.

## A real certificate with certbot

The compose file has an `acme-webroot` volume, served by nginx at
`http://<domain>/.well-known/acme-challenge/` on port 80. Point the domain's DNS at the host first.

On a first deploy there is a chicken-and-egg problem: the stack will not start without a
certificate, and the webroot volume exists only once the stack has run. Two ways out:

**Standalone, before the first start.** If port 80 is free, let certbot run its own temporary web
server, then start the stack with the result (see below):

```sh
certbot certonly --standalone -d example.com
```

**Bootstrap with a self-signed pair, then switch.** Start the stack once with the self-signed
certificate from the recipe [below](#a-self-signed-certificate-for-local-checks), but make the files
survive a reboot (not `/tmp`) and put the two variables in the root `.env`:

```sh
TLS_CERT_FILE=/srv/convertly-tls/cert.pem
TLS_KEY_FILE=/srv/convertly-tls/key.pem
docker compose -f docker-compose.prod.yml up -d --build --wait
```

The stack now runs and serves the challenge directory. Run certbot against its volume. Find the
volume's path on the host with `docker volume inspect <project>_acme-webroot` (the `Mountpoint`) and
use it as `-w`, or, if you cannot read the Docker data directory (Docker Desktop), run certbot in a
container that mounts the volume and keeps its state in a named volume:

```sh
certbot certonly --webroot -w <acme volume path> -d example.com
# or, without host access to the volume:
docker run --rm -v <project>_acme-webroot:/var/www/acme -v letsencrypt:/etc/letsencrypt \
  certbot/certbot certonly --webroot -w /var/www/acme -d example.com
```

Then point the two variables in the root `.env` at the files certbot wrote and recreate nginx, the
only service that reads them (the container mounts the new files only when it is created):

```sh
TLS_CERT_FILE=/etc/letsencrypt/live/example.com/fullchain.pem
TLS_KEY_FILE=/etc/letsencrypt/live/example.com/privkey.pem
docker compose -f docker-compose.prod.yml up -d --force-recreate --no-deps nginx
```

With the container variant, `/etc/letsencrypt` lives in a Docker volume, so set the two variables to
that volume's `Mountpoint` (`docker volume inspect letsencrypt`) plus `live/example.com/...`, or
bind-mount a host directory instead of the named volume.

For the standalone route, set the two variables to the files certbot wrote and start the stack as
usual with `docker compose -f docker-compose.prod.yml up -d --build --wait`.

Renew by cron (certbot only renews when the certificate is near expiry), then recreate the nginx
container so it picks up the new files:

```sh
certbot renew --webroot -w <acme volume path> \
  --deploy-hook "docker compose -f /path/to/docker-compose.prod.yml up -d --force-recreate --no-deps nginx"
```

The hook runs in certbot's environment (cron), which has none of your shell exports and may have a
short `PATH`. Put `TLS_CERT_FILE`, `TLS_KEY_FILE`, `SESSION_SECRET` and `JOB_SECRET_KEY` in the root `.env` (compose reads
it from the project directory of the `-f` file), and make sure `docker` is on the hook's `PATH`.
If the hook fails, the old container keeps serving the expiring certificate, so check the certbot
log for hook errors.

The two files are single-file bind mounts: Docker resolves the `live/` symlinks once, when the
container is created, and keeps the old file. certbot writes a new file and repoints the symlink, so
`nginx -s reload` would reload the old, expiring certificate. Recreating the container remounts the
current files (a few seconds of downtime). `nginx -s reload` is enough only if you overwrite the
same files in place.

The host paths must exist before the first start: if `TLS_CERT_FILE` points at a missing path, Docker
creates a directory there and nginx exits.

## A self-signed certificate for local checks

```sh
mkdir -p /tmp/convertly-tls
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost \
  -keyout /tmp/convertly-tls/key.pem -out /tmp/convertly-tls/cert.pem
export TLS_CERT_FILE=/tmp/convertly-tls/cert.pem TLS_KEY_FILE=/tmp/convertly-tls/key.pem
export SESSION_SECRET="$(openssl rand -hex 32)" JOB_SECRET_KEY="$(openssl rand -hex 32)"
make up-prod
```

Browsers warn about the certificate; `curl -k https://localhost/` skips the check. In Git Bash on
Windows, prefix `openssl` with `MSYS_NO_PATHCONV=1`, or it mangles `-subj /CN=localhost`.

## Behind another TLS proxy

If a load balancer or another proxy already terminates TLS, do not mount a certificate. Drop the
`443` server from `src/nginx/https.conf.template` (and the `443` port and the TLS mounts from the
compose file), and in the port-80 server replace the `301` location with
`include /etc/nginx/conf.d/snippets/api.conf;` and `include /etc/nginx/snippets/frontend.conf;`
(the same includes the 443 server has). Then have nginx trust the proxy's address so that the
real client IP, not the proxy's, reaches the API and the rate limits:

```nginx
set_real_ip_from 10.0.0.0/8;   # the proxy's address or network
real_ip_header X-Forwarded-For;
```

Put these in the server block. `X-Forwarded-For` is then taken from the proxy only; nginx still
overwrites the header it sends to the API with the resolved `$remote_addr`. Also make the proxy
send `X-Forwarded-Proto: https` and set that header from it instead of `$scheme`
(`src/nginx/proxy-headers.conf`), or the API will see plain HTTP.

## Upgrading a stack that ran as root

The api, worker and scheduler images now run as the non-root user `convertly` (UID/GID 10001), and
the `/data` mount point in each image belongs to it. A `storage` volume created by an older stack
is owned by root, so the new containers cannot write to it. The API does not crash: it keeps
answering and `/api/v1/ready` reports `503` with `Storage is not writable.`; uploads and conversions
fail until the volume is fixed. Delete the volumes once and start again (this removes stored uploads
and results, which expire anyway; stop the stack first):

```sh
docker compose -f docker-compose.prod.yml down -v
docker compose -f docker-compose.prod.yml up --build
```

To keep the files instead, run `chown -R 10001:10001` on the volume's `Mountpoint`
(`docker volume inspect <project>_storage`). The same applies to the dev stack
(`docker compose down -v`).

## Logs

nginx masks share tokens in its access logs. Its error-log lines for upstream failures (for
example `connect() failed` or `upstream timed out`) on `/api/v1/shared/` can still contain the raw
token, so keep error-log retention short.
