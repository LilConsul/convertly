import logging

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
