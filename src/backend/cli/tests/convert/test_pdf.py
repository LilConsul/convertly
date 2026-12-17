import json
import shutil
from pathlib import Path

import pytest

from cli.tests.conftest import run_main
from convertly_cli.convert import prompts
from convertly_cli.convert.command import redact_secret_args

pikepdf = pytest.importorskip("pikepdf")

_SAMPLE = Path(__file__).parents[3] / "core/tests/converters/samples/user-password.pdf"
_PASSWORD = "open-test-password"


@pytest.fixture
def locked(tmp_path):
    return Path(shutil.copyfile(_SAMPLE, tmp_path / "locked.pdf"))


def test_pdf_password_help(locked):
    result = run_main(locked, "--to", "pdf", "--help")
    assert result.exit_code == 0
    assert "Unlock PDF options" in result.stdout
    assert "--password" in result.stdout
    assert "Password for opening an encrypted PDF." in result.stdout


@pytest.mark.parametrize(
    ("password", "code"),
    [(None, "password_required"), ("wrong-test-password", "wrong_password")],
)
def test_password_errors_are_exit_3_and_safe(locked, tmp_path, password, code):
    log = tmp_path / "convertly.log"
    args = [] if password is None else ["--password", password]
    result = run_main(locked, "--to", "pdf", "--json", "--verbose", "--log-file", log, *args)
    assert result.exit_code == 3
    assert json.loads(result.stdout)["error"]["code"] == code
    if password is not None:
        assert password not in result.stdout + result.stderr + log.read_text()


def test_correct_password_unlocks_and_dry_run_omits_it(locked, tmp_path):
    log = tmp_path / "convertly.log"
    args = [locked, "--to", "pdf", f"--password={_PASSWORD}", "--verbose", "--log-file", log]
    planned = run_main(*args, "--dry-run", "--json")
    assert planned.exit_code == 0
    assert json.loads(planned.stdout)["options"] == {}
    result = run_main(*args)
    assert result.exit_code == 0
    with pikepdf.Pdf.open(locked.with_name("locked-1.pdf")) as pdf:
        assert not pdf.is_encrypted
    assert _PASSWORD not in planned.stdout + planned.stderr + result.stdout + result.stderr
    assert _PASSWORD not in log.read_text()


def test_wizard_prints_a_redacted_command(locked, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    monkeypatch.setattr(
        prompts, "wizard", lambda _commands: [str(locked), "--to", "pdf", "--password", _PASSWORD]
    )
    result = run_main()
    assert result.exit_code == 0
    assert "Next time: convertly" in result.stdout
    assert "--password=**********" in result.stdout
    assert _PASSWORD not in result.stdout + result.stderr


@pytest.mark.parametrize("flag", [["--password", _PASSWORD], [f"--password={_PASSWORD}"]])
@pytest.mark.parametrize("prefix", [["locked.pdf"], ["locked.pdf", "--log-file", "--"]])
def test_rerun_args_mask_password_values(prefix, flag):
    assert redact_secret_args([*prefix, *flag]) == [*prefix, "--password=**********"]


def test_password_with_a_leading_dash_is_one_value(tmp_path):
    password = "--example=option-shaped-password"
    src = tmp_path / "example.pdf"
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page()
        pdf.save(src, encryption=pikepdf.Encryption(owner="test-owner", user=password))
    result = run_main(src, "--to", "pdf", "--password", password, "--json")
    assert result.exit_code == 0
    assert password not in result.stdout + result.stderr
    with pikepdf.Pdf.open(tmp_path / "example-1.pdf") as pdf:
        assert not pdf.is_encrypted


def test_json_batch_uses_exit_3_when_a_password_is_required(locked, fake_trash):
    plain = Path(shutil.copyfile(_SAMPLE.with_name("plain.pdf"), locked.with_name("plain.pdf")))
    corrupt = locked.with_name("corrupt.pdf")
    corrupt.write_bytes(b"%PDF-1.7\ntruncated")
    result = run_main(corrupt, locked, plain, "--to", "pdf", "--replace", "--jobs", 1, "--json")
    assert result.exit_code == 3
    items = json.loads(result.stdout)["items"]
    assert [item["code"] for item in items] == ["invalid_input", "password_required", None]
    assert items[-1]["status"] == "converted"
    assert fake_trash.names() == [plain.name]
