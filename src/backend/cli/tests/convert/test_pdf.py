import json
import shutil
from pathlib import Path

import pytest
from pikepdf import Pdf

from cli.tests.conftest import run_main
from convertly_cli.convert import prompts
from convertly_cli.convert.options import redact_secret_args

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
def test_password_errors_are_exit_4_and_safe(locked, tmp_path, password, code):
    log = tmp_path / "convertly.log"
    args = [] if password is None else ["--password", password]
    result = run_main(locked, "--to", "pdf", "--json", "--verbose", "--log-file", log, *args)
    assert result.exit_code == 4
    assert json.loads(result.stdout)["error"]["code"] == code
    if password is not None:
        assert password not in result.stdout + result.stderr + log.read_text()


def test_correct_password_unlocks_and_dry_run_masks_it(locked, tmp_path):
    log = tmp_path / "convertly.log"
    args = [locked, "--to", "pdf", f"--password={_PASSWORD}", "--verbose", "--log-file", log]
    planned = run_main(*args, "--dry-run", "--json")
    assert planned.exit_code == 0
    assert json.loads(planned.stdout)["options"] == {"password": "**********"}
    result = run_main(*args)
    assert result.exit_code == 0
    with Pdf.open(locked.with_name("locked-1.pdf")) as pdf:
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
    assert "--password '**********'" in result.stdout
    assert _PASSWORD not in result.stdout + result.stderr


def test_rerun_args_mask_attached_and_separate_passwords():
    assert redact_secret_args(["locked.pdf", "--password", _PASSWORD]) == [
        "locked.pdf",
        "--password",
        "**********",
    ]
    assert redact_secret_args(["locked.pdf", f"--password={_PASSWORD}"]) == [
        "locked.pdf",
        "--password=**********",
    ]
