import logging

from convertly_api import main
from convertly_core.infra.logs import JsonFormatter
from convertly_core.settings import Settings


def test_run_passes_reload_and_log_level_from_settings(monkeypatch):
    calls: list[dict[str, object]] = []
    monkeypatch.setattr("uvicorn.run", lambda *_args, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(main, "settings", Settings(api_reload=True, log_level="DEBUG"))

    main.run()

    assert calls[0]["reload"] is True
    assert calls[0]["log_level"] == "debug"
    assert calls[0]["log_config"] is None  # uvicorn keeps the root logger and its format


def test_run_logs_json_when_asked(monkeypatch):
    monkeypatch.setattr("uvicorn.run", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main, "settings", Settings(_env_file=None, log_format="json"))
    root = logging.getLogger()
    saved = root.handlers[:]
    try:
        main.run()
        formatter = root.handlers[0].formatter
        assert isinstance(formatter, JsonFormatter)
        assert formatter.service == "api"
    finally:
        root.handlers[:] = saved


def test_dev_session_secret_logs_a_warning(caplog):
    main.warn_about_insecure_settings(Settings(_env_file=None))
    assert "SESSION_SECRET" in caplog.text


def test_real_session_secret_logs_nothing(caplog):
    main.warn_about_insecure_settings(Settings(_env_file=None, session_secret="s" * 40))
    assert caplog.text == ""


def test_redis_client_gives_up_after_the_timeout():
    client = main.redis_client(Settings(_env_file=None, redis_timeout_seconds=2))

    kwargs = client.connection_pool.connection_kwargs
    assert kwargs["socket_timeout"] == 2
    assert kwargs["socket_connect_timeout"] == 2
