from convertly_worker.main import run


def test_run_placeholder(capsys):
    run()
    assert "not wired up" in capsys.readouterr().out
