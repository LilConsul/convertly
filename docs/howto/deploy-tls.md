# Deploy with TLS

| Status | Updated | Design by |
|:--|:--|:--|
| Current | 2026-12-10 | [Yehor Karabanov](https://github.com/yehorkarabanov) |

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

## A real certificate with certbot

The compose file has an `acme-webroot` volume, served by nginx at
`http://<domain>/.well-known/acme-challenge/` on port 80. Point the domain's DNS at the host,
then get the certificate once with the stack's own webroot. Find the volume path on the host with
`docker volume inspect <project>_acme-webroot` (the `Mountpoint`), then:

```sh
certbot certonly --webroot -w <acme volume path> -d example.com
```

Set the two variables to the files certbot wrote and start the stack:

```sh
TLS_CERT_FILE=/etc/letsencrypt/live/example.com/fullchain.pem
TLS_KEY_FILE=/etc/letsencrypt/live/example.com/privkey.pem
docker compose -f docker-compose.prod.yml up -d --build --wait
```

Renew by cron (certbot only renews when the certificate is near expiry), then reload nginx so it
picks up the new files:

```sh
certbot renew --webroot -w <acme volume path> \
  --deploy-hook "docker compose -f /path/to/docker-compose.prod.yml exec nginx nginx -s reload"
```

The bind mount follows the `live/` symlinks, so no restart is needed, only the reload.

## A self-signed certificate for local checks

```sh
mkdir -p /tmp/convertly-tls
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost \
  -keyout /tmp/convertly-tls/key.pem -out /tmp/convertly-tls/cert.pem
export TLS_CERT_FILE=/tmp/convertly-tls/cert.pem TLS_KEY_FILE=/tmp/convertly-tls/key.pem
make up-prod
```

Browsers warn about the certificate; `curl -k https://localhost/` skips the check. In Git Bash on
Windows, prefix `openssl` with `MSYS_NO_PATHCONV=1`, or it mangles `-subj /CN=localhost`.

## Behind another TLS proxy

If a load balancer or another proxy already terminates TLS, do not mount a certificate. Drop the
`443` server from `src/nginx/https.conf.template` (and the `443` port and the TLS mounts from the
compose file), serve the app on port 80, and have nginx trust the proxy's address so that the
real client IP, not the proxy's, reaches the API and the rate limits:

```nginx
set_real_ip_from 10.0.0.0/8;   # the proxy's address or network
real_ip_header X-Forwarded-For;
```

Put these in the server block. `X-Forwarded-For` is then taken from the proxy only; nginx still
overwrites the header it sends to the API with the resolved `$remote_addr`. Also make the proxy
send `X-Forwarded-Proto: https` and set that header from it instead of `$scheme`
(`src/nginx/proxy-headers.conf`), or the API will see plain HTTP.

## Logs

nginx masks share tokens in its access logs. Its error-log lines for upstream failures (for
example `connect() failed` or `upstream timed out`) on `/api/v1/shared/` can still contain the raw
token, so keep error-log retention short.
