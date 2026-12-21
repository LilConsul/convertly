import functools
import io
import shutil
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass

import pytest
import rich_click.rich_click
from click.testing import CliRunner

from convertly_cli.app import cli
from convertly_cli.common.output import close_logging


@pytest.fixture(autouse=True)
def _reset_logging():
    """Undo what `configure_logging` did: a test that leaves a handler or DEBUG level behind
    would print into later tests that run in the same worker."""
    yield
    close_logging()


@pytest.fixture(autouse=True)
def _cache_dir(tmp_path, monkeypatch):
    """Every CLI test gets its own completion cache folder: `main` refreshes it after a run."""
    monkeypatch.setenv("CONVERTLY_CACHE_DIR", str(tmp_path / "cache"))
    return tmp_path / "cache"


@pytest.fixture(autouse=True)
def _tools_dir(tmp_path, monkeypatch):
    """Every CLI test gets its own folder for installed programs, empty at the start."""
    monkeypatch.setenv("CONVERTLY_TOOLS_DIR", str(tmp_path / "tools"))


def _isolate_data_dir(monkeypatch, folder):
    """Put convertly's data folder (completion scripts, the right-click menu's record) in `folder`.

    Set in the environment, so the processes a test starts get it too.
    """
    for var in ("APPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(var, str(folder / "appdata"))
    if sys.platform == "darwin":  # no variable for the folder itself there
        monkeypatch.setenv("HOME", str(folder / "home"))


@pytest.fixture(scope="session", autouse=True)
def _session_folders(tmp_path_factory):
    """No real data or cache folder in wider fixtures either: pytest sets them up before per-test ones."""
    folder = tmp_path_factory.mktemp("session")
    with pytest.MonkeyPatch.context() as monkeypatch:
        _isolate_data_dir(monkeypatch, folder)
        monkeypatch.setenv("CONVERTLY_CACHE_DIR", str(folder / "cache"))
        yield


@pytest.fixture(autouse=True)
def _data_dir(tmp_path, monkeypatch):
    """Every CLI test gets its own data folder."""
    _isolate_data_dir(monkeypatch, tmp_path)


@pytest.fixture(autouse=True)
def _no_real_registry(monkeypatch):
    """No CLI test may open the user's real right-click menu: the registry needs a throwaway root."""
    if sys.platform == "win32":
        from convertly_cli.integrate import windows

        def refuse():
            raise AssertionError("a test opened the real registry")

        monkeypatch.setattr(windows, "WinRegistry", refuse)


@pytest.fixture(autouse=True)
def _no_real_shell_copy(monkeypatch):
    """No CLI test may add to the user's undo history in Explorer: `--undoable` places nothing.

    Tests that check the placing replace `undo.system_copier` themselves.
    """
    from convertly_cli.convert import undo

    monkeypatch.setattr(undo, "system_copier", lambda: None)


class _ShownNotifier:
    """A start notifier that has already finished, without having shown anything."""

    def wait(self, timeout=None):  # noqa: ARG002 - the signature of Popen.wait
        return 0

    def kill(self):
        pass


@pytest.fixture(autouse=True)
def _no_real_notice(monkeypatch):
    """No CLI test may show a real notification, a toast or a message box.

    A start notice's program is never started, and an end notice's never runs: `show` reports
    success without showing anything. Tests that check notices replace `notify.start` and
    `notify.show` themselves; `common/test_notify.py` puts the real ones back.
    """
    from convertly_cli.common import notify

    monkeypatch.setattr(notify, "_launch", lambda _argv, _env: _ShownNotifier())
    monkeypatch.setattr(notify, "_starting", [])
    monkeypatch.setattr(notify, "_run", lambda _notice: True)
    monkeypatch.setattr(notify, "_message_box", lambda _notice: None)


@pytest.fixture(autouse=True)
def _no_real_clipboard(monkeypatch):
    """No CLI test may read or replace what the user has copied."""
    from convertly_cli.clip import clipboard

    def refuse(*_args):
        raise AssertionError("a test used the real clipboard")

    monkeypatch.setattr(clipboard, "_grab", refuse)
    monkeypatch.setattr(clipboard, "_run", refuse)


@pytest.fixture(autouse=True)
def _plain_terminal(monkeypatch):
    """CI sets FORCE_COLOR and GITHUB_ACTIONS, which make rich-click colour the help; tests expect a plain one.

    rich-click reads those variables once, at import, into `FORCE_TERMINAL`, so that is reset too.
    """
    for var in ("FORCE_COLOR", "PY_COLORS", "GITHUB_ACTIONS"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(rich_click.rich_click, "FORCE_TERMINAL", None)


@pytest.fixture
def few_pixels(monkeypatch):
    """Hold images to 1000 pixels, as CONVERTLY_MAX_IMAGE_PIXELS=1000 would.

    Opening an image sets Pillow's global limit, so the original is put back afterwards.
    """
    from PIL import Image

    from convertly_core.core_settings import CoreSettings
    from convertly_core.optimize import ssim

    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", Image.MAX_IMAGE_PIXELS)
    monkeypatch.setattr(ssim, "core_settings", CoreSettings(max_image_pixels=1000))


def run(*args, **kwargs):
    return CliRunner().invoke(cli, list(map(str, args)), **kwargs)


@dataclass(frozen=True, slots=True)
class MainResult:
    exit_code: int
    stdout: str
    stderr: str


def run_main(*args):
    """Run the console entry point, so the top-level handling (Ctrl+C, usage errors) runs too."""
    from convertly_cli.app import main

    out, err = io.StringIO(), io.StringIO()
    code = 0
    with redirect_stdout(out), redirect_stderr(err):
        try:
            main([str(a) for a in args])
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    return MainResult(code, out.getvalue(), err.getvalue())


@pytest.fixture
def png(tmp_path):
    image = pytest.importorskip("PIL.Image")  # only tests that use this fixture need Pillow
    p = tmp_path / "photo.png"
    image.new("RGB", (8, 8), "red").save(p)
    return p


@pytest.fixture
def isolated_registry(monkeypatch):
    """An empty registry for the test; the real one is restored afterwards."""
    from convertly_core.framework import registry, requirements

    registry.classes()  # load real converters now, so _load() won't refill the empty registry
    monkeypatch.setattr(registry, "_by_name", {})
    monkeypatch.setattr(registry, "_by_pair", {})
    requirements.clear_cache()
    yield
    requirements.clear_cache()


@pytest.fixture
def make_converter():
    """Factory for throwaway Converter subclasses (not registered)."""
    from typing import override

    from pydantic import create_model

    from convertly_core.framework.converter import Converter

    def factory(name, sources, targets, *, requires=(), body=None, fields=None):
        run_body = body or _default_body

        class Made(Converter):
            @override
            def _convert(self, src, source, target, work_dir):
                return run_body(self, src, target, work_dir)

        cls = create_model(name, __base__=Made, **(fields or {}))
        cls.name = name
        cls.sources = frozenset(sources)
        cls.targets = frozenset(targets)
        cls.requires = tuple(requires)
        return cls

    return factory


def _default_body(_self, _src, target, work_dir):
    from convertly_core.framework.models import ConverterOutput

    out = work_dir / f"out.{target}"
    out.write_bytes(b"data")
    return ConverterOutput(files=[out])


# The bash script runs on bash 3.2 (macOS /bin/bash) and newer: it uses `complete -o nosort` (4.4)
# and `compopt` (4.0) only where bash has them. test_command.py checks the 3.2 path on any bash.
MIN_BASH = (3, 2)


@functools.cache
def supported_bash():
    """(path, "") of the bash on PATH if the completion script runs on it, else (None, why not)."""
    found = shutil.which("bash")
    if found is None or "system32" in found.lower():  # not WSL's launcher
        return None, "needs bash on PATH"
    out = subprocess.run(
        [found, "-c", 'echo "${BASH_VERSINFO[0]} ${BASH_VERSINFO[1]}"'],
        capture_output=True,
        text=True,
        check=False,
    )
    version = tuple(int(part) for part in out.stdout.split() if part.isdigit())
    if len(version) != 2 or version < MIN_BASH:
        shown = ".".join(map(str, version)) or "unknown"
        return None, f"needs bash {'.'.join(map(str, MIN_BASH))}+, {found} is {shown}"
    return found, ""


needs_bash = pytest.mark.skipif(supported_bash()[0] is None, reason=supported_bash()[1])


def bash_path():
    """The supported bash on PATH; skips the test when there is none (see `needs_bash`)."""
    found, why = supported_bash()
    if found is None:
        pytest.skip(why)
    return found


def complete(line, shell="bash"):
    """Ask the CLI for completions of `line` (the command line up to the cursor) as `shell` would.

    Returns (type, value) pairs. `line` starts with the program name, like the shell sends it.
    """
    from click.shell_completion import split_arg_string

    env = {"_CONVERTLY_COMPLETE": f"{shell}_complete", "COMP_WORDS": line}
    if shell == "bash":
        words = split_arg_string(line)
        env["COMP_CWORD"] = str(len(words) if line.endswith(" ") else len(words) - 1)
    r = CliRunner().invoke(cli, [], prog_name="convertly", env=env)
    sep = "," if shell == "bash" else "\t"
    return [tuple(row.split(sep)[:2]) for row in r.stdout.splitlines()]
