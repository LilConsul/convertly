"""Logs never carry session credentials, share tokens, cookies or file names."""

import asyncio
import hashlib
import json
import logging

from fastapi.testclient import TestClient

from convertly_api.common.cookies import COOKIE_NAME
from convertly_api.common.logfilter import AccessFields, MaskSharedTokens
from convertly_api.main import app
from convertly_core.infra import keys
from convertly_core.infra.functions.conversions import START, SUCCEED
from convertly_core.infra.logs import JsonFormatter, Service
from convertly_core.infra.records import ConversionRecord, FileRecord, now_ms

ACCESS_FORMAT = '%s - "%s %s HTTP/%s" %d'
SECRET_NAME = "secret-name"
# The test client's own request logs: not the server's, so not audited.
CLIENT_LOGGERS = ("httpx", "httpcore")


def access_record(path: str) -> logging.LogRecord:
    """A record as uvicorn's access logger makes it."""
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        ACCESS_FORMAT,
        ("203.0.113.7:51000", "GET", path, "1.1", 200),
        None,
    )


def test_access_log_masks_share_token():
    record = access_record("/api/v1/shared/abc.def?download=1")

    assert MaskSharedTokens().filter(record)

    message = record.getMessage()
    assert "/api/v1/shared/***?download=1" in message
    assert "abc.def" not in message


def test_access_log_keeps_other_paths():
    record = access_record("/api/v1/files/abc/content")

    MaskSharedTokens().filter(record)

    assert "/api/v1/files/abc/content" in record.getMessage()


def test_the_filter_is_on_the_uvicorn_access_logger():
    access = logging.getLogger("uvicorn.access")
    assert any(isinstance(f, MaskSharedTokens) for f in access.filters)


def _succeed(redis, conv_id: str, sha256: str) -> None:
    """Finish a conversion the way the worker does; the result reuses the upload's blob."""
    now = now_ms()
    conv = ConversionRecord.from_hash(conv_id, asyncio.run(redis.hgetall(keys.conv(conv_id))))
    asyncio.run(START(redis, conv, attempt=1, worker="w1", now=now))
    result = FileRecord(
        id=f"r{conv_id}",
        owner=conv.owner,
        name=f"{SECRET_NAME}.jpg",
        size=3,
        format="jpg",
        sha256=sha256,
        created_at=now,
        expires_at=conv.expires_at,
        kind="result",
    )
    assert asyncio.run(SUCCEED(redis, conv, result, worker="w1", now=now, report=None)) == 1


def test_no_secrets_or_names_in_logs(client, redis, make_png, caplog):
    caplog.set_level(logging.DEBUG)
    png = make_png()

    uploaded = client.post("/api/v1/files", files={"file": (f"{SECRET_NAME}.png", png)}).json()
    body = {"file_id": uploaded["id"], "targets": ["jpg"], "options": {}}
    conv = client.post("/api/v1/conversions", json=body).json()
    _succeed(redis, conv["id"], hashlib.sha256(png).hexdigest())
    url = client.post(f"/api/v1/conversions/{conv['id']}/share").json()["url"]
    download = TestClient(app).get(url)
    assert download.status_code == 200
    assert client.get(f"/api/v1/files/r{conv['id']}/content").status_code == 200

    credential = client.cookies[COOKIE_NAME]
    token = url.rsplit("/", 1)[1]
    secrets = (credential, credential.split(".")[0], token, SECRET_NAME)
    server_records = [r for r in caplog.records if not r.name.startswith(CLIENT_LOGGERS)]
    assert server_records, "nothing was logged: the capture proves nothing"
    as_json = JsonFormatter(Service.API)
    for record in server_records:
        # Both formats: the text message and the whole JSON line (its http fields included).
        for line in (record.getMessage(), as_json.format(record)):
            leaked = [secret for secret in secrets if secret in line]
            assert not leaked, f"{record.name} logged a secret: {line!r}"


def test_json_access_lines_mask_the_share_token():
    record = access_record("/api/v1/shared/tok.sig")
    for kind in (MaskSharedTokens, AccessFields):  # the order `logfilter.install` adds them in
        kind().filter(record)

    line = json.loads(JsonFormatter(Service.API).format(record))

    assert line["http"] == {
        "client": "203.0.113.7:51000",
        "method": "GET",
        "path": "/api/v1/shared/***",
        "version": "1.1",
        "status": 200,
    }


def test_access_fields_run_after_the_mask():
    names = [type(f).__name__ for f in logging.getLogger("uvicorn.access").filters]
    assert names.index("MaskSharedTokens") < names.index("AccessFields")
