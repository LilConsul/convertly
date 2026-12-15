import sys

import pytest

import convertly_cli
from convertly_cli.main import main


def _forget_the_app(monkeypatch):
    """Make the next `from convertly_cli import app` import everything again, as a new process would.

    The entry point and the completion fast path stay: they are what runs before the app.
    """
    keep = ("convertly_cli.main", "convertly_cli.completion")
    for name in [
        n for n in sys.modules if n.startswith("convertly_cli.") and not n.startswith(keep)
    ]:
        monkeypatch.delitem(sys.modules, name)
        monkeypatch.delattr(convertly_cli, name.split(".")[1], raising=False)


@pytest.mark.parametrize("package", ["questionary", "rich_click", "send2trash"])
def test_main_reports_missing_dependency(package, monkeypatch, capsys):
    _forget_the_app(monkeypatch)
    monkeypatch.delitem(sys.modules, package, raising=False)
    monkeypatch.setitem(sys.modules, package, None)  # `import package` raises ModuleNotFoundError

    with pytest.raises(SystemExit) as exc:
        main(["--help"])

    err = capsys.readouterr().err
    assert exc.value.code == 5
    assert f"the Python package '{package}' is missing" in err
    assert "make install-cli" in err
    assert "Traceback" not in err
