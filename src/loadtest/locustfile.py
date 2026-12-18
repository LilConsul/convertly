"""Simulated users for the dev stack (compose profile `loadtest`, docs/howto/load-testing.md).

Each Locust user is one browser-like visitor with its own session cookie and its own client IP
(sent as X-Forwarded-For, which the dev API trusts), so the API's per-session and per-IP rate
limits see many people, not one. Visitors browse the catalog, upload small generated PNGs and
convert them, poll until the result is ready and download it; some submit batches, cancel, or
upload a broken file, so the dashboard also shows failures, cancels and retries.

Standard library and Locust only: the stock locustio/locust image runs it as it is.
"""

import random
import struct
import time
import zlib

from locust import HttpUser, between, task

API = "/api/v1"
TARGETS = ("jpg", "webp")
POLL_SECONDS = 1.0
POLL_LIMIT_SECONDS = 120.0
FINISHED = {"succeeded", "failed", "cancelled", "partially_succeeded"}


def png(width: int, height: int) -> bytes:
    """A noisy RGB PNG of `width` x `height` (noise, so it does not compress to nothing)."""
    raw = bytearray()
    for _ in range(height):
        raw.append(0)  # filter: none
        raw.extend(random.randbytes(width * 3))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b"")


def random_ip() -> str:
    return f"10.{random.randint(0, 255)}.{random.randint(0, 255)}.{random.randint(1, 254)}"


class Visitor(HttpUser):
    """One person using the web app: their own session and IP for the whole run."""

    wait_time = between(1, 5)

    def on_start(self) -> None:
        self.client.headers.update(
            {
                "X-Forwarded-For": random_ip(),
                # The CSRF guard wants it on cookie-authenticated writes, as the frontend sends.
                "X-Requested-With": "convertly-loadtest",
            }
        )
        self.client.get(f"{API}/session", name="/session")

    # --- helpers ---------------------------------------------------------------------------

    def upload(self, content: bytes, name: str = "photo.png") -> str | None:
        response = self.client.post(f"{API}/files", files={"file": (name, content, "image/png")}, name="/files [upload]")
        return response.json().get("id") if response.ok else None

    def wait_for(self, href: str, name: str) -> dict | None:
        deadline = time.monotonic() + POLL_LIMIT_SECONDS
        while time.monotonic() < deadline:
            response = self.client.get(href, name=name)
            if not response.ok:
                return None
            body = response.json()
            if body.get("status") in FINISHED:
                return body
            time.sleep(POLL_SECONDS)
        return None

    def convert(self, file_id: str, target: str) -> dict | None:
        response = self.client.post(
            f"{API}/conversions",
            json={"file_id": file_id, "targets": [target], "options": {}},
            name="/conversions [submit]",
        )
        return response.json() if response.ok else None

    # --- what visitors do --------------------------------------------------------------------

    @task(6)
    def convert_a_photo(self) -> None:
        size = random.choice((64, 256, 512, 1024))
        file_id = self.upload(png(size, size))
        if file_id is None:
            return
        conversion = self.convert(file_id, random.choice(TARGETS))
        if conversion is None:
            return
        done = self.wait_for(conversion["href"], "/conversions/{id}")
        if done and done.get("result"):
            self.client.get(f"{done['result']['href']}/content", name="/files/{id}/content")

    @task(3)
    def browse(self) -> None:
        for path in ("/formats", "/converters", "/limits", "/queue"):
            self.client.get(f"{API}{path}", name=path)

    @task(2)
    def look_at_history(self) -> None:
        self.client.get(f"{API}/conversions", name="/conversions [list]")
        self.client.get(f"{API}/files", name="/files [list]")

    @task(1)
    def convert_a_batch(self) -> None:
        file_ids = [fid for fid in (self.upload(png(128, 128)) for _ in range(random.randint(2, 5))) if fid]
        if not file_ids:
            return
        response = self.client.post(
            f"{API}/batches", json={"file_ids": file_ids, "targets": ["jpg"]}, name="/batches [submit]"
        )
        if not response.ok:
            return
        done = self.wait_for(response.json()["href"], "/batches/{id}")
        if done and done.get("status") != "failed":
            self.client.get(f"{done['href']}/archive", name="/batches/{id}/archive")

    @task(1)
    def change_their_mind(self) -> None:
        file_id = self.upload(png(1024, 1024))
        conversion = self.convert(file_id, "webp") if file_id else None
        if conversion:
            self.client.delete(conversion["href"], name="/conversions/{id} [cancel]")

    @task(1)
    def upload_a_broken_file(self) -> None:
        # Looks like a PNG by name and magic bytes, but the rest is garbage: the worker fails it.
        broken = b"\x89PNG\r\n\x1a\n" + random.randbytes(2048)
        file_id = self.upload(broken, "broken.png")
        conversion = self.convert(file_id, "jpg") if file_id else None
        if conversion:
            self.wait_for(conversion["href"], "/conversions/{id}")
