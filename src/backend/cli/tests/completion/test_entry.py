"""The console entry point: Tab is answered from the cache before the app is imported."""

import json
import os
import statistics
import subprocess
import sys
import time

import pytest

from cli.tests.completion.conftest import env_for
from cli.tests.completion.test_fast import PNG
from convertly_cli.app import cli
from convertly_cli.completion import cache, catalog

# Every test here starts real processes, and a full run takes seconds.
pytestmark = pytest.mark.slow

HEAVY = ("click", "rich", "rich_click", "pydantic", "questionary")
# Standard-library modules the fast path avoids: together ~180 ms of a Windows Tab.
SLOW_STDLIB = ("dataclasses", "inspect", "logging", "zipfile", "tempfile")
_RUN = "from convertly_cli.main import main; main()"
# Prints the loaded modules when the process exits, even through sys.exit.
_SPY = (
    "import atexit, sys\n"
    "atexit.register(lambda: sys.stderr.write('MODULES ' + ' '.join(sorted(sys.modules))))\n" + _RUN
)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "photo.png").write_bytes(PNG)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _run(code, line=None, shell="bash", args=(), cache_dir=None, timeout=60):
    env = {**os.environ, "CONVERTLY_CACHE_DIR": str(cache_dir or cache.cache_dir())}
    if line is not None:
        env |= {"_CONVERTLY_COMPLETE": f"{shell}_complete", **env_for(shell, line)}
    return subprocess.run(
        [sys.executable, "-c", code, *args],
        capture_output=True,
        env=env,
        timeout=timeout,
        check=False,
    )


@pytest.fixture(scope="module")
def warm_bytes(tmp_path_factory):
    """A catalog written the way a user's first Tab writes it: one full run in a real process.

    Built once per module and copied into each test's cache folder, since a full run is slow.
    """
    folder = tmp_path_factory.mktemp("warm")
    assert _run(_RUN, "convertly ", cache_dir=folder).returncode == 0
    return next(folder.glob("completion-*.json")).read_bytes()


@pytest.fixture
def warm(warm_bytes):
    """Put the warm catalog in this test's cache folder."""
    path = cache.cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(warm_bytes)
    assert cache.read() is not None


def _modules(stderr):
    text = stderr.decode("utf-8", "replace")
    return text.rpartition("MODULES ")[2].split()


@pytest.mark.usefixtures("folder", "warm")
def test_fast_completion_imports_nothing_heavy():
    run = _run(_SPY, "convertly photo.png -t ")
    assert run.returncode == 0
    assert b"jpg" in run.stdout
    modules = _modules(run.stderr)
    assert not {m.split(".")[0] for m in modules} & set(HEAVY)
    assert not [
        m for m in modules if m.startswith(("convertly_core.framework", "convertly_core.engine"))
    ]
    assert not set(modules) & set(SLOW_STDLIB)


@pytest.mark.usefixtures("folder", "warm")
# Bytes and encodings only a real process shows (LF on Windows, UTF-8); test_fast.py covers the
# logic for every shell in-process.
@pytest.mark.parametrize(
    ("shell", "line"),
    [
        ("bash", "convertly photo.png -t "),
        ("powershell", 'convertly "mé ph'),
        ("zsh", "convertly "),
    ],
)
def test_subprocess_output_matches_full_path(tmp_path, shell, line):
    fast = _run(_RUN, line, shell)
    full = _run(_RUN, line, shell, cache_dir=tmp_path / "empty")  # no cache: the full path answers
    assert fast.returncode == full.returncode == 0
    assert fast.stdout == full.stdout


@pytest.mark.usefixtures("folder")
def test_first_completion_writes_the_cache():
    assert not cache.cache_path().exists()
    run = _run(_RUN, "convertly photo.png -t ")
    assert run.returncode == 0
    stored = cache.read()
    assert stored is not None
    assert "image" in stored["converter_names"]


@pytest.mark.usefixtures("folder")
def test_version_run_does_not_touch_the_cache():
    run = _run(_RUN, args=["version"])
    assert run.returncode == 0
    assert not cache.cache_path().exists()


@pytest.mark.usefixtures("folder", "warm")
def test_formats_run_refreshes_a_stale_catalog():
    data = cache.read()
    assert data is not None
    data["converter_names"] = ["stale"]
    cache.write(data)
    run = _run(_RUN, args=["formats", "--json"])
    assert run.returncode == 0
    stored = cache.read()
    assert stored is not None
    assert stored["converter_names"] != ["stale"]


@pytest.mark.usefixtures("folder")
def test_unwritable_cache_is_ignored(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    run = _run(_RUN, args=["formats", "--json"], cache_dir=blocker)
    assert run.returncode == 0
    assert json.loads(run.stdout)
    tab = _run(_RUN, "convertly photo.png -t ", cache_dir=blocker)
    assert tab.returncode == 0
    assert b"jpg" in tab.stdout


def _median_seconds(fn, n):
    times = []
    for _ in range(n):
        start = time.perf_counter()
        fn()
        times.append(time.perf_counter() - start)
    return statistics.median(times)


@pytest.mark.usefixtures("folder", "warm")
def test_fast_completion_is_faster(tmp_path):
    fast = _median_seconds(lambda: _run(_RUN, "convertly photo.png -t "), 2)
    fresh = iter(range(2))  # each full run gets an empty cache folder, so none can answer fast
    full = _median_seconds(
        lambda: _run(_RUN, "convertly photo.png -t ", cache_dir=tmp_path / f"x{next(fresh)}"), 2
    )
    assert fast < full


def test_refresh_cost_is_small():
    catalog.refresh(cli)  # writes once; the timed calls only rebuild and compare
    assert _median_seconds(lambda: catalog.refresh(cli), 5) < 0.05


def test_main_still_exports_cli():
    from convertly_cli import main as entry

    assert entry.cli is cli
