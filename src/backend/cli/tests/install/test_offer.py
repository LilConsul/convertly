"""The question about ffmpeg that a conversion asks when it needs it."""

import json
from unittest.mock import Mock

import pytest
from pydantic import Field

from cli.tests.conftest import run_main
from convertly_cli.convert import prompts, suggest
from convertly_cli.install import installer, offer
from convertly_cli.install.builds import Build
from convertly_cli.install.installer import InstallError
from convertly_core.framework import registry, requirements
from convertly_core.framework.programs import managed_path
from convertly_core.framework.requirements import Program

BUILD = Build("https://example.invalid/ffmpeg.whl", 38_893_844, "00", "9.0.2")


@pytest.fixture
def answer(monkeypatch):
    """The answer to the question; `.call_count` says how often it was asked."""
    asked = Mock(return_value=True)
    monkeypatch.setattr(offer, "_confirm", asked)
    monkeypatch.setattr(prompts, "is_interactive", lambda: True)
    return asked


@pytest.fixture
def installs(monkeypatch):
    """`installer.install`, putting a stand-in in place without a download."""

    def place(_build, *, progress):  # noqa: ARG001 - the signature of install
        path = managed_path("ffmpeg")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"ffmpeg")
        path.chmod(0o755)
        requirements.clear_cache()
        return path

    made = Mock(side_effect=place)
    monkeypatch.setattr(installer, "install", made)
    monkeypatch.setattr(installer, "build_for_this_system", lambda _: BUILD)
    return made


@pytest.fixture(autouse=True)
def converters(isolated_registry, make_converter, empty_path):  # noqa: ARG001 - order matters
    """png -> jpg works; png -> mp4 and gif -> mp4 need ffmpeg."""
    registry.register(make_converter("plain", {"png"}, {"jpg"}))
    needs = (Program("ffmpeg", managed=True),)
    fps = {"fps": (int, Field(12, description="Frames per second."))}
    registry.register(make_converter("video", {"png", "gif"}, {"mp4"}, requires=needs, fields=fps))
    requirements.clear_cache()
    yield
    requirements.clear_cache()


@pytest.fixture
def gifs(tmp_path):
    paths = [tmp_path / f"{n}.gif" for n in "abc"]
    for path in paths:
        path.write_bytes(b"GIF89a")
    return paths


@pytest.fixture
def png(tmp_path):
    path = tmp_path / "in.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    return path


def test_yes_installs_then_converts(png, answer, installs):
    r = run_main(png, "-t", "mp4")
    assert r.exit_code == 0, r.stderr
    assert (answer.call_count, installs.call_count) == (1, 1)
    assert png.with_suffix(".mp4").exists()


def test_no_fails_with_the_command(png, answer, installs):
    answer.return_value = False
    r = run_main(png, "-t", "mp4")
    assert r.exit_code == 5
    assert "convertly install ffmpeg" in r.stderr
    assert not installs.called


def test_esc_stops(png, answer, installs):
    answer.side_effect = KeyboardInterrupt
    assert run_main(png, "-t", "mp4").exit_code == 130
    assert not installs.called


@pytest.mark.parametrize("flag", ["--json", "--quiet", "--dry-run"])
def test_never_asks_with(png, gifs, answer, installs, flag):
    assert run_main(png, "-t", "mp4", flag).exit_code == 5
    run_main(*gifs, "-t", "mp4", flag)
    assert not answer.called
    assert not installs.called


def test_never_asks_without_a_terminal(png, gifs, answer, installs, monkeypatch):
    monkeypatch.setattr(prompts, "is_interactive", lambda: False)
    assert run_main(png, "-t", "mp4").exit_code == 5
    assert run_main(*gifs, "-t", "mp4").exit_code == 4
    assert not answer.called
    assert not installs.called


def test_not_asked_when_not_needed(png, answer, installs):  # noqa: ARG001
    assert run_main(png, "-t", "jpg").exit_code == 0
    assert not answer.called


def test_batch_asks_once(gifs, answer, installs):  # noqa: ARG001
    r = run_main(*gifs, "-t", "mp4", "-j", "1")
    assert r.exit_code == 0, r.stderr
    assert answer.call_count == 1
    assert all(path.with_suffix(".mp4").exists() for path in gifs)


def test_batch_no_fails_those_files(gifs, answer, installs):  # noqa: ARG001
    answer.return_value = False
    r = run_main(*gifs, "-t", "mp4", "-j", "1")
    assert r.exit_code == 4
    assert "convertly install ffmpeg" in r.stdout + r.stderr


def test_batch_with_ready_targets_is_not_asked(gifs, png, answer, installs):  # noqa: ARG001
    """The gifs have no way to jpg: they are skipped, and nothing asks about ffmpeg."""
    run_main(png, *gifs, "-t", "jpg", "-j", "1")
    assert not answer.called
    assert png.with_suffix(".jpg").exists()


def test_no_build_for_this_system(png, answer, installs, monkeypatch):  # noqa: ARG001
    monkeypatch.setattr(installer, "build_for_this_system", lambda _: None)
    assert run_main(png, "-t", "mp4").exit_code == 5
    assert not answer.called
    assert suggest.pickable_targets("gif") == []


def test_failed_download(png, answer, installs):  # noqa: ARG001
    installs.side_effect = InstallError("cannot download ffmpeg: no route")
    r = run_main(png, "-t", "mp4")
    assert r.exit_code == 5
    assert "cannot download ffmpeg: no route" in r.stderr


def test_question_names_the_size(monkeypatch, capsys):
    confirm = Mock(return_value=Mock(ask=lambda: True))
    monkeypatch.setattr(prompts.questionary, "confirm", confirm)
    assert offer._confirm(BUILD) is True
    assert capsys.readouterr().err == "ffmpeg is needed for video and was not found on PATH.\n"
    assert confirm.call_args.args == ("Download it now (39 MB, GPL build from PyPI)?",)
    assert confirm.call_args.kwargs == {"default": True}


@pytest.mark.usefixtures("installs")
def test_picker_keeps_installable_targets_selectable(monkeypatch):
    select = Mock(return_value=Mock(ask=lambda: "mp4"))
    monkeypatch.setattr(prompts.questionary, "select", select)
    assert prompts.pick_target("a.gif", "gif") == "mp4"
    (choice,) = select.call_args.kwargs["choices"]
    assert choice.disabled is None
    assert choice.title == "mp4 (needs ffmpeg, 39 MB download)"


@pytest.mark.parametrize("args", [[], ["--fps", "5"]])
def test_picked_target_is_installed_for(gifs, answer, installs, monkeypatch, args):
    """The only target needs ffmpeg: it is offered, also when an option was typed."""
    monkeypatch.setattr(prompts, "pick_target", lambda _name, _source, only: only[0])
    r = run_main(gifs[0], *args)
    assert r.exit_code == 0, r.stderr
    assert (answer.call_count, installs.call_count) == (1, 1)


def test_quiet_picker_offers_only_what_works(gifs, answer, installs):  # noqa: ARG001
    r = run_main(gifs[0], "--json")
    assert r.exit_code == 2
    assert json.loads(r.stdout)["error"]["suggestions"] == []


def test_pandoc_question_names_the_official_release(monkeypatch, capsys):
    from convertly_cli.install.pandoc_builds import PANDOC

    confirm = Mock(return_value=True)
    monkeypatch.setattr(prompts, "confirm", confirm)
    assert offer._confirm(PANDOC["linux-x86_64"]) is True
    assert "Pandoc" in capsys.readouterr().err
    assert "official release from GitHub" in confirm.call_args.args[0]
