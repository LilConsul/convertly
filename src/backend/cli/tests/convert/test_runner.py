import os
import queue
import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import replace

import pytest

import convertly_cli.convert.runner as runner_mod
from convertly_cli.convert.runner import run_batch
from convertly_core.engine import (
    BatchFinished,
    BatchInput,
    BatchPlan,
    Failed,
    ItemFinished,
    ItemProgress,
    ItemStarted,
    plan_batch,
)
from convertly_core.framework import registry
from convertly_core.framework.models import ConverterOutput


def _pngs(folder, count):
    image = pytest.importorskip("PIL.Image")  # the real image converter needs Pillow
    paths = []
    for n in range(count):
        path = folder / f"img{n}.png"
        image.new("RGB", (8, 8), "red").save(path)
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


def _finished_once(events, plan):
    """Every todo item finished exactly once, and BatchFinished came last and only once."""
    finished = [e.index for e in events if isinstance(e, ItemFinished)]
    assert sorted(finished) == list(range(len(plan.items)))
    assert [e.type for e in events].count("batch_finished") == 1
    assert isinstance(events[-1], BatchFinished)


class _ThreadManager:
    """Stands in for `multiprocessing.Manager()`: the same Queue, in this process."""

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def Queue(self):  # noqa: N802 - mirrors SyncManager.Queue
        return queue.Queue()


class _ThreadPool(ThreadPoolExecutor):
    """Stands in for `ProcessPoolExecutor`, so converters defined in a test run in the pool."""

    def terminate_workers(self):
        return None


@pytest.fixture
def thread_pool(monkeypatch):
    """Run the pool path in threads of this process."""
    monkeypatch.setattr(runner_mod, "ProcessPoolExecutor", _ThreadPool)
    monkeypatch.setattr(runner_mod, "Manager", _ThreadManager)
    monkeypatch.setattr(runner_mod, "_init_worker", lambda *_args: None)


@pytest.fixture
def register(monkeypatch, make_converter):
    """Register txt -> html converters on a copy of the registry; returns the factory."""
    registry.classes()  # load the real converters first, so _load() won't refill the copies
    monkeypatch.setattr(registry, "_by_name", dict(registry._by_name))
    monkeypatch.setattr(registry, "_by_pair", dict(registry._by_pair))

    def add(name, body, *, queue="fast"):
        cls = make_converter(name, {"txt"}, {"html"}, body=body)
        cls.queue = queue
        registry.register(cls)

    return add


def _texts(folder, *names):
    paths = []
    for name in names:
        path = folder / f"{name}.txt"
        path.write_text("hi", encoding="utf-8")
        paths.append(path)
    return paths


def _html(work_dir, target):
    out = work_dir / f"out.{target}"
    out.write_bytes(b"<p>hi</p>")
    return ConverterOutput(files=[out])


@pytest.fixture
def raising(monkeypatch, register):
    """A txt -> html converter whose `convert` raises the given error for files named bad*."""
    real = runner_mod.convert

    def install(error):
        register("textdoc", lambda _self, _src, target, work_dir: _html(work_dir, target))

        def convert(src, *args, **kwargs):
            if src.name.startswith("bad"):
                raise error
            return real(src, *args, **kwargs)

        monkeypatch.setattr(runner_mod, "convert", convert)

    return install


@pytest.mark.usefixtures("thread_pool")
@pytest.mark.parametrize("jobs", [1, 2])
def test_unexpected_error_fails_only_its_item(tmp_path, raising, jobs):
    raising(RuntimeError("boom"))
    plan = _plan(_texts(tmp_path, "a", "bad", "c"), "html")
    events = []

    finished = _run(plan, events, jobs=jobs)

    failed = [e for e in events if isinstance(e, ItemFinished) and e.status == "failed"]
    assert [(e.code, e.message) for e in failed] == [("error", "unexpected error: boom")]
    assert (finished.converted, finished.failed) == (2, 1)
    _finished_once(events, plan)


@pytest.mark.usefixtures("thread_pool")
def test_broken_pool_fails_its_items_and_starts_no_more(tmp_path, raising):
    raising(BrokenProcessPool("a child died"))
    plan = _plan(_texts(tmp_path, "bad1", "bad2", "c", "d"), "html")
    events = []

    finished = _run(plan, events, jobs=2)

    statuses = {e.index: e.status for e in events if isinstance(e, ItemFinished)}
    assert statuses == {0: "failed", 1: "failed", 2: "not_started", 3: "not_started"}
    assert finished == BatchFinished(
        converted=0, skipped=0, failed=2, not_started=2, interrupted=False
    )
    _finished_once(events, plan)


@pytest.mark.usefixtures("thread_pool")
def test_interrupt_in_pool_reports_every_item(tmp_path, register):
    register("textdoc", lambda _self, _src, target, work_dir: _html(work_dir, target))
    plan = _plan(_texts(tmp_path, "a", "b", "c", "d"), "html")
    events = []

    def listener(event):
        events.append(event)
        # Emitted here, before item 1 is submitted, so items 2 and 3 never start: a child's own
        # progress arrives late, and an instant conversion could let item 2 finish before it.
        if isinstance(event, ItemStarted) and event.index == 1:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_batch(
            plan,
            jobs=2,
            fail_fast=False,
            keep_times=False,
            verbose=False,
            log_file=None,
            on_event=listener,
        )

    _finished_once(events, plan)
    assert events[-1].interrupted
    statuses = {e.index: e.status for e in events if isinstance(e, ItemFinished)}
    assert statuses[2] == statuses[3] == "not_started"
    reported = {e.output for e in events if isinstance(e, ItemFinished) and e.output}
    assert reported == set(tmp_path.glob("*.html"))


@pytest.mark.skipif(
    threading.current_thread() is not threading.main_thread(), reason="signals need the main thread"
)
def test_ctrl_c_is_held_until_the_next_conversion_and_a_second_one_ignored(tmp_path):
    paths = _pngs(tmp_path, 3)
    plan = _plan(paths)
    events = []

    def listener(event):
        events.append(event)
        if isinstance(event, ItemStarted) and event.index == 1:
            signal.raise_signal(signal.SIGINT)  # held: no conversion is running
        if isinstance(event, ItemFinished) and event.status == "not_started":
            signal.raise_signal(signal.SIGINT)  # a second Ctrl+C while winding up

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

    _finished_once(events, plan)
    statuses = {e.index: e.status for e in events if isinstance(e, ItemFinished)}
    assert statuses == {0: "converted", 1: "not_started", 2: "not_started"}
    assert events[-1].interrupted
    assert not paths[1].with_suffix(".jpg").exists()
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_fail_fast_after_a_planning_failure_starts_nothing(tmp_path):
    planned = _plan(_pngs(tmp_path, 3))
    failed = replace(planned.items[0], outcome=Failed("invalid_input", "cannot read"))
    plan = BatchPlan(planned.target, (failed, *planned.items[1:]))
    events = []

    finished = _run(plan, events, fail_fast=True)

    assert not any(isinstance(e, ItemStarted) for e in events)
    assert (finished.failed, finished.not_started) == (1, 2)
    _finished_once(events, plan)


@pytest.fixture
def slow_converter(register):
    """A registered `slow` txt -> html converter that records how many of it run at once."""
    lock = threading.Lock()
    state = {"running": 0, "most": 0}

    def body(_self, _src, target, work_dir):
        with lock:
            state["running"] += 1
            state["most"] = max(state["most"], state["running"])
        time.sleep(0.05)
        with lock:
            state["running"] -= 1
        return _html(work_dir, target)

    register("slowdoc", body, queue="slow")
    return state


@pytest.mark.usefixtures("thread_pool")
def test_one_slow_at_a_time(tmp_path, slow_converter):
    finished = _run(_plan(_texts(tmp_path, "doc0", "doc1", "doc2"), "html"), [], jobs=3)

    assert finished.converted == 3
    assert slow_converter["most"] == 1


def _in_place(paths, target="jpg"):
    return plan_batch([BatchInput(p, None) for p in paths], target, {}, in_place=True)


def _finished(events):
    return {e.index: e for e in events if isinstance(e, ItemFinished)}


@pytest.mark.usefixtures("thread_pool")
@pytest.mark.parametrize("jobs", [1, 2])
def test_in_place_other_format_trashes_original(tmp_path, fake_trash, jobs):
    (src,) = _pngs(tmp_path, 1)
    events = []
    _run(_in_place([src]), events, jobs=jobs)

    (done,) = _finished(events).values()
    assert (done.status, done.trashed, done.output) == ("converted", True, tmp_path / "img0.jpg")
    assert fake_trash.names() == ["img0.png"]
    assert not src.exists()


def test_in_place_same_format_takes_the_name(tmp_path, fake_trash):
    (src,) = _pngs(tmp_path, 1)
    events = []
    _run(_in_place([src], target="png"), events)

    (done,) = _finished(events).values()
    assert (done.status, done.trashed, done.output) == ("converted", True, src)
    assert fake_trash.names() == ["img0.png"]
    assert src.exists()
    assert not list(tmp_path.glob(".*.convertly-replace"))


@pytest.mark.parametrize(
    ("target", "kept"), [("jpg", "img0.jpg"), ("png", ".img0.png.convertly-replace")]
)
def test_in_place_trash_failure_fails_item(tmp_path, fake_trash, target, kept):
    (src,) = _pngs(tmp_path, 1)
    fake_trash.error = OSError("no trash on this drive")
    events = []
    _run(_in_place([src], target=target), events)

    (done,) = _finished(events).values()
    assert (done.status, done.code, done.trashed) == ("failed", "trash_failed", False)
    assert "could not move img0.png to the trash" in done.message
    assert (target == "jpg") or kept in done.message
    assert src.exists()
    assert (tmp_path / kept).exists()


def test_in_place_failed_conversion_keeps_original(tmp_path, fake_trash):
    (good,) = _pngs(tmp_path, 1)
    bad = tmp_path / "zz.png"
    bad.write_bytes(b"\x89PNG broken")
    events = []
    _run(_in_place([good, bad]), events)

    assert fake_trash.names() == ["img0.png"]
    assert bad.exists()


def test_in_place_interrupt_trashes_nothing_unfinished(tmp_path, fake_trash):
    paths = _pngs(tmp_path, 3)
    events = []

    def listener(event):
        events.append(event)
        if isinstance(event, ItemProgress) and event.index == 1:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_batch(
            _in_place(paths),
            jobs=1,
            fail_fast=False,
            keep_times=False,
            verbose=False,
            log_file=None,
            on_event=listener,
        )

    assert fake_trash.names() == ["img0.png"]
    assert paths[1].exists()
    assert paths[2].exists()


def test_in_place_fail_fast_keeps_later_originals(tmp_path, fake_trash):
    bad = tmp_path / "a.png"
    bad.write_bytes(b"\x89PNG broken")
    paths = _pngs(tmp_path, 2)
    events = []
    _run(_in_place([bad, *paths]), events, fail_fast=True)

    assert fake_trash.names() == []
    assert all(p.exists() for p in paths)


@pytest.mark.usefixtures("fake_trash")
def test_in_place_rename_failure_reports_the_trashed_original(tmp_path, monkeypatch):
    (src,) = _pngs(tmp_path, 1)
    real_replace = type(src).replace

    def locked(self, target):
        if self.name.endswith(".convertly-replace"):
            raise PermissionError(13, "file in use")
        return real_replace(self, target)

    monkeypatch.setattr(type(src), "replace", locked)
    events = []
    _run(_in_place([src], target="png"), events)

    (done,) = _finished(events).values()
    assert (done.status, done.code, done.trashed) == ("failed", "rename_failed", True)
    assert "img0.png was moved to the trash" in done.message
    assert ".img0.png.convertly-replace" in done.message
    assert done.output == tmp_path / ".img0.png.convertly-replace"


def test_in_place_unexpected_trash_error_fails_only_its_item(tmp_path, fake_trash, monkeypatch):
    paths = _pngs(tmp_path, 2)
    calls = []

    def flaky(path):
        calls.append(path)
        if len(calls) == 1:
            raise TypeError("bad backend")
        fake_trash(path)

    monkeypatch.setattr(runner_mod.trash, "move_to_trash", flaky)
    events = []
    _run(_in_place(paths), events)

    done = _finished(events)
    assert (done[0].status, done[0].code) == ("failed", "trash_failed")
    assert "bad backend" in done[0].message
    assert done[1].status == "converted"
    assert paths[0].exists()
    assert not paths[1].exists()


@pytest.mark.slow
@pytest.mark.parametrize("jobs", [1, 2])
def test_report_reaches_item_finished(tmp_path, jobs):
    """With jobs=2 the report travels back from a real child process, so it must pickle."""
    paths = _pngs(tmp_path, 2)
    events = []

    _run(_plan(paths, "webp"), events, jobs=jobs)

    finished = [e for e in events if isinstance(e, ItemFinished)]
    assert len(finished) == 2
    assert all(e.report is not None and e.report.kind == "webp" for e in finished)
