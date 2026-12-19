import json
import shutil
from pathlib import Path
from unittest.mock import Mock

import pytest

from cli.tests.conftest import run, run_main
from convertly_cli.convert import prompts

pikepdf = pytest.importorskip("pikepdf")

_SAMPLES = Path(__file__).parents[3] / "core/tests/converters/samples"
_PASSWORD = "open-test-password"


@pytest.fixture
def locked(tmp_path):
    return Path(shutil.copyfile(_SAMPLES / "user-password.pdf", tmp_path / "locked.pdf"))


@pytest.fixture
def hidden_prompt(monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    question = Mock(return_value=Mock(ask=Mock(return_value=_PASSWORD)))
    monkeypatch.setattr(prompts.questionary, "password", question)
    return question


def test_pdf_password_is_not_a_command_line_option(locked):
    result = run(locked, "--to", "pdf", "--help")
    assert result.exit_code == 0
    assert "--password" not in result.stdout
    formats = run_main("formats", "pdf_unlock")
    assert formats.exit_code == 0
    assert "--password" not in formats.stdout
    assert "prompt for a password" in " ".join(result.stdout.split())
    assert run_main(locked, "--to", "pdf", "--password", _PASSWORD).exit_code == 2


def test_json_returns_password_required_without_prompting(locked, hidden_prompt):
    result = run_main(locked, "--to", "pdf", "--json")
    assert result.exit_code == 3
    assert json.loads(result.stdout)["error"]["code"] == "password_required"
    hidden_prompt.assert_not_called()


def test_wrong_password_exits_3_without_echo_or_another_prompt(locked, hidden_prompt):
    wrong = "wrong-test-password"
    hidden_prompt.return_value.ask.return_value = wrong
    result = run_main(locked, "--to", "pdf")
    assert result.exit_code == 3
    assert "The password could not open this PDF." in result.stderr
    assert wrong not in result.stdout + result.stderr
    hidden_prompt.assert_called_once_with("Password for locked.pdf:")


def test_dry_run_does_not_prompt(locked, hidden_prompt):
    result = run_main(locked, "--to", "pdf", "--dry-run", "--json")
    assert result.exit_code == 0
    assert json.loads(result.stdout)["options"] == {}
    hidden_prompt.assert_not_called()


def test_pdf_unlock_prompts_and_keeps_password_out_of_output(locked, hidden_prompt, tmp_path):
    log = tmp_path / "convertly.log"
    result = run_main(locked, "--to", "pdf", "--verbose", "--log-file", log)
    assert result.exit_code == 0
    hidden_prompt.assert_called_once_with("Password for locked.pdf:")
    assert _PASSWORD not in result.stdout + result.stderr + log.read_text()
    with pikepdf.Pdf.open(locked.with_name("locked-1.pdf")) as pdf:
        assert not pdf.is_encrypted


def test_wizard_rerun_hint_contains_only_the_file_and_target(locked, hidden_prompt, monkeypatch):
    monkeypatch.setattr(prompts, "pick_file", lambda: locked)
    monkeypatch.setattr(prompts, "pick_target", lambda *_args: "pdf")
    result = run_main()
    assert result.exit_code == 0
    hidden_prompt.assert_called_once_with("Password for locked.pdf:")
    assert "Next time: convertly" in result.stdout
    assert "--password" not in result.stdout
    assert _PASSWORD not in result.stdout + result.stderr


@pytest.mark.parametrize("jobs", [1, 2])
def test_pdf_batch_prompts_for_only_the_locked_file(locked, hidden_prompt, fake_trash, jobs):
    plain = Path(shutil.copyfile(_SAMPLES / "plain.pdf", locked.with_name("plain.pdf")))
    result = run_main(locked, plain, "--to", "pdf", "--replace", "--jobs", jobs)
    assert result.exit_code == 0
    hidden_prompt.assert_called_once_with("Password for locked.pdf:")
    assert _PASSWORD not in result.stdout + result.stderr
    with pikepdf.Pdf.open(locked) as pdf:
        assert not pdf.is_encrypted
    assert fake_trash.names() == [locked.name, plain.name]


def test_json_batch_uses_exit_3_when_a_password_is_required(locked, hidden_prompt, fake_trash):
    plain = Path(shutil.copyfile(_SAMPLES / "plain.pdf", locked.with_name("plain.pdf")))
    corrupt = locked.with_name("corrupt.pdf")
    corrupt.write_bytes(b"%PDF-1.7\ntruncated")
    result = run_main(corrupt, locked, plain, "--to", "pdf", "--replace", "--jobs", 1, "--json")
    assert result.exit_code == 3
    items = json.loads(result.stdout)["items"]
    assert [item["code"] for item in items] == ["invalid_input", "password_required", None]
    assert items[-1]["status"] == "converted"
    assert fake_trash.names() == [plain.name]
    hidden_prompt.assert_not_called()


def test_batch_uses_exit_3_for_a_wrong_password(locked, hidden_prompt, fake_trash):
    hidden_prompt.return_value.ask.return_value = "wrong-test-password"
    result = run_main(locked, "--to", "pdf", "--replace")
    assert result.exit_code == 3
    assert "The password could not open this PDF." in result.stdout + result.stderr
    assert not fake_trash.names()
