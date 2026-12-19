#!/bin/sh
# Smoke test for the edge nginx against a running stack: sh src/nginx/smoke.sh [base-url]
# Checks the per-IP rate-limit backstop (429 with the API error body), that health stays open and
# that share tokens never reach the access log (needs docker compose in the current directory).
# That a client-sent X-Forwarded-For does not reach the API is checked by hand (see the howto).
set -eu

base="${1:-http://localhost}"
burst="${NGINX_API_BURST:-100}"
n=$((burst + 200))
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# One curl, n parallel transfers, so the burst really lands inside one second. -i keeps the
# status line and headers in each output file.
curl -s -Z --parallel-max "$n" -i -o "$tmp/r.#1" "$base/api/v1/formats?n=[1-$n]"

hit=""
for f in "$tmp"/r.*; do
    if head -n 1 "$f" | grep -q ' 429'; then
        hit="$f"
        break
    fi
done
[ -n "$hit" ] || { echo "FAIL: no 429 in $n parallel requests" >&2; exit 1; }
grep -q '"code": "rate_limited"' "$hit" || { echo "FAIL: 429 body lacks rate_limited" >&2; exit 1; }
grep -qi '^x-request-id:' "$hit" || { echo "FAIL: 429 lacks X-Request-ID" >&2; exit 1; }
grep -q 'error-codes.md#rate_limited' "$hit" || { echo "FAIL: 429 body lacks the error-codes link" >&2; exit 1; }
grep -qi '^retry-after: 1' "$hit" || { echo "FAIL: 429 lacks Retry-After" >&2; exit 1; }
echo "ok: 429 with rate_limited body and X-Request-ID"

# Let the bucket drain before the health check.
sleep 2
code="$(curl -s -o /dev/null -w '%{http_code}' -H 'X-Forwarded-For: 1.2.3.4' "$base/api/v1/health")"
[ "$code" = 200 ] || { echo "FAIL: /api/v1/health returned $code" >&2; exit 1; }
echo "ok: /api/v1/health"

# Share tokens are capabilities: they must never reach the access log. The API route may not exist
# yet (404), only the log line matters.
token="tok.$$.$(date +%s)"
curl -s -o /dev/null "$base/api/v1/shared/$token?x=1"
sleep 1
logs="$(docker compose logs --no-log-prefix nginx 2>&1)"
echo "$logs" | grep -F '/api/v1/shared/***' >/dev/null \
    || { echo "FAIL: masked share path missing from the access log" >&2; exit 1; }
if echo "$logs" | grep -F "$token" >/dev/null; then
    echo "FAIL: share token leaked into the access log" >&2
    exit 1
fi
echo "ok: share token masked in the access log"

# A request line over nginx's buffer is refused with the API's error body, not nginx's HTML page.
long="$(head -c 9000 /dev/zero | tr '\0' a)"
body="$(curl -s -w '\n%{http_code}' "$base/api/v1/formats?x=$long")"
[ "$(echo "$body" | tail -n 1)" = 414 ] || { echo "FAIL: a 9000-byte URI was not refused with 414" >&2; exit 1; }
echo "$body" | grep -q '"code": "uri_too_long"' || { echo "FAIL: 414 body lacks uri_too_long" >&2; exit 1; }
echo "ok: 414 with uri_too_long body"
