import json
import logging
from typing import TextIO

import pytest

from convertly_core.infra import logs


def test_records_carry_the_current_request_id():
    logs.install_request_id()
    token = logs.request_id.set("req-1")
    try:
        record = logging.getLogger("x").makeRecord("x", logging.INFO, "f", 1, "m", (), None)
    finally:
        logs.request_id.reset(token)

    assert record.__dict__["request_id"] == "req-1"


def test_records_outside_a_request_get_a_dash():
    logs.install_request_id()

    record = logging.getLogger("x").makeRecord("x", logging.INFO, "f", 1, "m", (), None)

    assert record.__dict__["request_id"] == "-"


def test_install_is_idempotent():
    logs.install_request_id()
    factory = logging.getLogRecordFactory()

    logs.install_request_id()

    assert logging.getLogRecordFactory() is factory


def test_log_format_shows_the_request_id():
    assert "%(request_id)s" in logs.LOG_FORMAT


def record_of(name="x", msg="m", args=(), exc_info=None):
    logs.install_request_id()
    return logging.getLogger(name).makeRecord(name, logging.INFO, "f", 1, msg, args, exc_info)


def test_json_lines_have_exactly_the_documented_fields():
    rid, cid = logs.request_id.set("req-1"), logs.conversion_id.set("c1")
    try:
        record = record_of(msg="converted %s in %d ms", args=("c1", 5))
    finally:
        logs.request_id.reset(rid)
        logs.conversion_id.reset(cid)

    line = json.loads(logs.JsonFormatter(logs.Service.WORKER).format(record))

    assert set(line) == {
        "time",
        "level",
        "logger",
        "message",
        "service",
        "request_id",
        "conversion_id",
    }
    assert line["message"] == "converted c1 in 5 ms"
    assert line["service"] == "worker"
    assert line["request_id"] == "req-1"
    assert line["conversion_id"] == "c1"
    assert line["level"] == "INFO"
    assert line["time"].endswith("Z")


def test_json_lines_outside_a_request_have_null_ids():
    line = json.loads(logs.JsonFormatter(logs.Service.API).format(record_of()))
    assert line["request_id"] is None
    assert line["conversion_id"] is None


def boom():
    raise ValueError("boom")


def test_json_lines_carry_the_traceback_on_one_line():
    with pytest.raises(ValueError, match="boom") as caught:
        boom()
    record = record_of(exc_info=(caught.type, caught.value, caught.tb))

    text = logs.JsonFormatter(logs.Service.API).format(record)

    assert "\n" not in text
    assert "ValueError: boom" in json.loads(text)["exc_info"]


def test_json_lines_carry_the_http_fields_a_service_put_on_the_record():
    record = record_of()
    record.http = {"method": "GET", "status": 200}

    line = json.loads(logs.JsonFormatter(logs.Service.API).format(record))

    assert line["http"] == {"method": "GET", "status": 200}


def test_json_lines_ignore_an_http_attribute_that_is_not_a_dict():
    record = record_of()
    record.http = "GET /"

    assert "http" not in json.loads(logs.JsonFormatter(logs.Service.API).format(record))


def test_configure_logging_picks_the_format():
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    try:
        logs.configure_logging("INFO", fmt="json", service=logs.Service.SCHEDULER)
        assert isinstance(root.handlers[0].formatter, logs.JsonFormatter)
        logs.configure_logging("INFO", service=logs.Service.SCHEDULER)
        assert root.handlers[0].formatter._fmt == logs.LOG_FORMAT
    finally:
        root.handlers[:], _ = saved
        root.setLevel(saved[1])


def test_use_format_switches_plain_stream_handlers_only():
    root = logging.getLogger()
    plain, capture = logging.StreamHandler(), CaptureHandler()
    root.addHandler(plain)
    root.addHandler(capture)
    try:
        logs.use_format("json", logs.Service.WORKER)
        assert isinstance(plain.formatter, logs.JsonFormatter)
        assert capture.formatter is None
    finally:
        root.removeHandler(plain)
        root.removeHandler(capture)


class CaptureHandler(logging.StreamHandler[TextIO]):
    """Stands in for pytest's capture handler, a StreamHandler subclass."""
