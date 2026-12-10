import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import convertly_cli.convert.runner as runner_mod
from convertly_cli.convert.runner import run_batch
from convertly_core.engine import (
    BatchFinished,
    BatchInput,
    ItemFinished,
    ItemProgress,
    ItemStarted,
    plan_batch,
)
from convertly_core.framework import registry

Image = pytest.importorskip("PIL.Image")  # the real image converter needs Pillow


def _pngs(folder, count):
    paths = []
    for n in range(count):
        path = folder / f"img{n}.png"
        Image.new("RGB", (8, 8), "red").save(path)
        paths.append(path)
    return paths


def _plan(paths, target="jpg"):
    return plan_batch([BatchInput(p, None) for p in paths], target, {})


def _run(plan, events, *, jobs=1, fail_fast=False, keep_times=False):
    return run_batch(
        plan,
        jobs=jobs,
        fail_fast=fail_fast,
        keep_times=keep_times,
        verbose=False,
        log_file=None,
        on_event=events.append,
    )


def _shape(events):
    """Each event as (type, index), BatchFinished as its type alone."""
    return [(e.type, getattr(e, "index", None)) for e in events if e.type != "item_progress"]


def test_events_order_in_process(tmp_path):
    paths = _pngs(tmp_path, 2)
    (tmp_path / "notes.zzz").write_bytes(b"\x00\x01")  # unknown format: skipped at planning
    plan = _plan([*paths, tmp_path / "notes.zzz"])
    events = []

    finished = _run(plan, events)

    assert _shape(events) == [
        ("item_finished", 2),
        ("item_started", 0),
        ("item_finished", 0),
        ("item_started", 1),
        ("item_finished", 1),
        ("batch_finished", None),
    ]
    progress = [e for e in events if isinstance(e, ItemProgress)]
    assert {e.index for e in progress} == {0, 1}
    assert events[-1] == finished
    assert finished == BatchFinished(
        converted=2, skipped=1, failed=0, not_started=0, interrupted=False
    )
    done = [e for e in events if isinstance(e, ItemFinished) and e.status == "converted"]
    assert all(e.output.exists() and e.output_size == e.output.stat().st_size for e in done)


def test_fail_fast_leaves_rest_not_started(tmp_path):
    first, second, third = _pngs(tmp_path, 3)
    second.write_bytes(b"\x89PNG\r\n\x1a\n" + b"broken" * 10)
    events = []

    finished = _run(_plan([first, second, third]), events, fail_fast=True)

    statuses = {e.index: e.status for e in events if isinstance(e, ItemFinished)}
    assert statuses == {0: "converted", 1: "failed", 2: "not_started"}
    assert not any(isinstance(e, ItemStarted) and e.index == 2 for e in events)
    assert finished.not_started == 1
    assert finished.failed == 1
    assert not third.with_suffix(".jpg").exists()


def test_without_fail_fast_a_failure_does_not_stop(tmp_path):
    first, second, third = _pngs(tmp_path, 3)
    second.write_bytes(b"\x89PNG\r\n\x1a\n" + b"broken" * 10)
    events = []

    finished = _run(_plan([first, second, third]), events)

    failed = next(e for e in events if isinstance(e, ItemFinished) and e.status == "failed")
    assert failed.code is not None
    assert failed.message
    assert (finished.converted, finished.failed) == (2, 1)


def test_interrupt_reports_and_reraises(tmp_path):
    paths = _pngs(tmp_path, 3)
    plan = _plan(paths)
    events = []

    def listener(event):
        events.append(event)
        if isinstance(event, ItemProgress) and event.index == 1:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_batch(
            plan,
            jobs=1,
            fail_fast=False,
            keep_times=False,
            verbose=False,
            log_file=None,
            on_event=listener,
        )

    assert events[-1] == BatchFinished(
        converted=1, skipped=0, failed=0, not_started=2, interrupted=True
    )
    assert not plan.items[1].output.exists()
    assert not list(tmp_path.glob("*.convertly-tmp"))
    assert not list(tmp_path.glob(".*.convertly-tmp"))


def test_keep_times(tmp_path):
    paths = _pngs(tmp_path, 2)
    for path in paths:
        os.utime(path, (1_000_000_000, 1_000_000_000))

    _run(_plan(paths), [], keep_times=True)

    assert [p.with_suffix(".jpg").stat().st_mtime for p in paths] == [1_000_000_000] * 2


@pytest.mark.slow
def test_pool_converts_all(tmp_path):
    paths = _pngs(tmp_path, 4)
    events = []

    finished = _run(_plan(paths), events, jobs=2)

    assert finished.converted == 4
    assert all(p.with_suffix(".jpg").exists() for p in paths)
    assert {e.index for e in events if isinstance(e, ItemProgress)} == {0, 1, 2, 3}
    for index in range(4):
        mine = [e.type for e in events if getattr(e, "index", None) == index]
        assert mine[0] == "item_started"
        assert mine[-1] == "item_finished"
    assert events[-1] == finished


class _ThreadManager:
    """Stands in for `multiprocessing.Manager()`: the same Queue, in this process."""

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def Queue(self):  # noqa: N802 - mirrors SyncManager.Queue
        return queue.Queue()


@pytest.fixture
def slow_converter(monkeypatch, make_converter):
    """A registered `slow` txt -> html converter that records how many of it run at once."""
    registry.classes()  # load the real converters first, so _load() won't refill the copies
    monkeypatch.setattr(registry, "_by_name", dict(registry._by_name))
    monkeypatch.setattr(registry, "_by_pair", dict(registry._by_pair))
    lock = threading.Lock()
    state = {"running": 0, "most": 0}

    def body(_self, _src, target, work_dir):
        from convertly_core.framework.models import ConverterOutput

        with lock:
            state["running"] += 1
            state["most"] = max(state["most"], state["running"])
        time.sleep(0.05)
        with lock:
            state["running"] -= 1
        out = work_dir / f"out.{target}"
        out.write_bytes(b"<p>hi</p>")
        return ConverterOutput(files=[out])

    cls = make_converter("slowdoc", {"txt"}, {"html"}, body=body)
    cls.queue = "slow"
    registry.register(cls)
    return state


def test_one_slow_at_a_time(tmp_path, monkeypatch, slow_converter):
    monkeypatch.setattr(runner_mod, "ProcessPoolExecutor", ThreadPoolExecutor)
    monkeypatch.setattr(runner_mod, "Manager", _ThreadManager)
    monkeypatch.setattr(runner_mod, "_init_worker", lambda *_args: None)
    paths = []
    for n in range(3):
        path = tmp_path / f"doc{n}.txt"
        path.write_text("hi", encoding="utf-8")
        paths.append(path)

    finished = _run(_plan(paths, "html"), [], jobs=3)

    assert finished.converted == 3
    assert slow_converter["most"] == 1
