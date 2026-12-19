import io
import json
import sys
from dataclasses import replace
from pathlib import Path

from rich.console import Console
from tests.convert.test_convert import UNICODE_NAME

from convertly_cli.common.output import Mode
from convertly_cli.convert import batch_output as bo
from convertly_cli.convert.batch_output import (
    LINES_UP_TO,
    RichOutput,
    batch_output,
    shared_root,
    shorten,
)
from convertly_core.engine import (
    BatchFinished,
    BatchItem,
    BatchPlan,
    ItemFinished,
    ItemStarted,
    Skipped,
)
from convertly_core.errors import SkipCode
from convertly_core.framework.models import WebpReport

ROOT = Path("photos")
COMMAND = ["convertly", "photos", "-r", "-t", "webp"]


def _item(name, *, outcome=None, dropped=(), renamed_from=None, size=1000):
    src = ROOT / name
    return BatchItem(
        src=src,
        source_format="png",
        input_size=size,
        converter="image",
        options={},
        dropped=dropped,
        output=None if outcome else src.with_suffix(".webp"),
        replace=False,
        renamed_from=renamed_from,
        outcome=outcome,
    )


def _plan(items):
    return BatchPlan(target="webp", items=tuple(items))


def _finished(
    index,
    status,
    *,
    output=None,
    code=None,
    message=None,
    input_size=1000,
    output_size=None,
):
    return ItemFinished(
        index=index,
        status=status,
        output=output,
        code=code,
        message=message,
        input_size=input_size,
        output_size=output_size,
        seconds=0.1,
    )


def _converted(index, plan, out=620):
    output = plan.items[index].output
    return _finished(index, "converted", output=output, output_size=out)


def _mixed():
    """48 converted, one skipped, one failed."""
    items = [_item(f"a{n}.png") for n in range(48)]
    items.append(
        _item("doc.pdf", outcome=Skipped(SkipCode.UNSUPPORTED, "pdf -> webp is not supported"))
    )
    items.append(_item("bad.png"))
    plan = _plan(items)
    events = [_finished(48, "skipped", code="unsupported", message="pdf -> webp is not supported")]
    for n in range(48):
        events += [ItemStarted(index=n, src=plan.items[n].src), _converted(n, plan)]
    events.append(_finished(49, "failed", code="invalid_input", message="truncated file"))
    events.append(
        BatchFinished(converted=48, skipped=1, failed=1, not_started=0, interrupted=False)
    )
    return plan, events


def _feed(out, events, command=COMMAND):
    for event in events:
        out(event)
    out.close(command)


def test_shorten():
    path = Path("photos/batch/img_0036_long_name.png")
    assert shorten(path, ROOT, 20) == "batch/img_…_name.png"
    assert shorten(path, ROOT, 20, ascii_only=True) == "batch/img...name.png"
    assert shorten(path, ROOT, 80) == "batch/img_0036_long_name.png"
    assert shorten(path, None, 80) == "photos/batch/img_0036_long_name.png"


def test_shared_root():
    assert shared_root([Path("p/a/1.png"), Path("p/b/2.png")]) == Path("p")
    assert shared_root([Path("p/a/1.png")]) == Path("p/a")
    assert shared_root([Path("1.png"), Path("2.png")]) is None
    assert shared_root([]) is None


def test_plain_summary_and_hint(capsys):
    plan, events = _mixed()
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events)
    out, err = capsys.readouterr()
    lines = out.splitlines()
    assert "converted a0.png -> a0.webp  -38%" in lines
    assert "skipped doc.pdf  pdf -> webp is not supported" in lines
    assert "failed bad.png  truncated file" in lines
    summary = next(line for line in lines if " converted, " in line)
    assert summary.startswith("48 converted, 1 skipped, 1 failed in ")
    assert summary.endswith(" s - 48.0 kB -> 29.8 kB (-38%)")
    at = lines.index(summary)
    assert lines[at + 1 : at + 3] == [
        "  skipped  doc.pdf  pdf -> webp is not supported",
        "  failed   bad.png  truncated file",
    ]
    assert lines[-1] == (
        "1 failed. Fix it, then convert only what is missing: "
        + " ".join([*COMMAND, "--skip-existing"])
    )
    assert err == ""
    assert out.isascii()


def test_plain_stopped_hint_and_existing_flag(capsys):
    plan = _plan([_item("a.png"), _item("b.png")])
    events = [
        _converted(0, plan),
        _finished(1, "not_started", input_size=None),
        BatchFinished(converted=1, skipped=0, failed=0, not_started=1, interrupted=True),
    ]
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events, [*COMMAND, "--skip-existing"])
    out = capsys.readouterr().out
    assert "1 converted, 0 skipped, 0 failed in " in out
    assert ", 1 not started" in out
    last = out.splitlines()[-1]
    assert last.startswith("Stopped at 1/2. Rerun to continue: ")
    assert last.count("--skip-existing") == 1


def test_hint_falls_back_when_command_is_wider_than_the_terminal(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "40")
    plan = _plan([_item("a.png")])
    events = [
        _finished(0, "failed", code="x", message="boom"),
        BatchFinished(converted=0, skipped=0, failed=1, not_started=0, interrupted=False),
    ]
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events, ["convertly", "x" * 60])
    assert capsys.readouterr().out.splitlines()[-1] == (
        "1 failed. Fix it, then convert only what is missing: the same command with --skip-existing"
    )


def test_dropped_and_renamed_lines(capsys):
    items = [
        _item("a.png", dropped=("lossless",)),
        _item("b.png", dropped=("lossless",), renamed_from=ROOT / "b.webp"),
    ]
    plan = _plan(items)
    events = [
        _converted(0, plan),
        _converted(1, plan),
        BatchFinished(converted=2, skipped=0, failed=0, not_started=0, interrupted=False),
    ]
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events)
    lines = capsys.readouterr().out.splitlines()
    assert "  --lossless not used for: a.png, b.png" in lines
    assert "  b.png -> b.webp (renamed: b.webp is taken)" in lines


def test_converted_lines_hidden_above_200(capsys):
    count = LINES_UP_TO + 1
    plan = _plan([_item(f"a{n}.png") for n in range(count - 1)] + [_item("bad.png")])
    events = [_converted(n, plan) for n in range(count - 1)]
    events.append(_finished(count - 1, "failed", code="x", message="boom"))
    events.append(
        BatchFinished(converted=count - 1, skipped=0, failed=1, not_started=0, interrupted=False)
    )
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events)
    out = capsys.readouterr().out
    assert "converted a0.png" not in out
    assert "failed bad.png  boom" in out
    assert out.count("failed bad.png") == 1

    _feed(batch_output(Mode.PLAIN, plan, verbose=True), events)
    assert "converted a0.png -> a0.webp" in capsys.readouterr().out


def _json_events():
    plan = _plan(
        [
            _item("a.png", dropped=("lossless",)),
            _item("doc.pdf", outcome=Skipped(SkipCode.UNSUPPORTED, "no")),
            _item("bad.png"),
            _item("later.png"),
        ]
    )
    events = [
        _finished(1, "skipped", code="unsupported", message="no"),
        _converted(0, plan),
        _finished(2, "failed", code="invalid_input", message="boom"),
        _finished(3, "not_started", input_size=None),
        BatchFinished(converted=1, skipped=1, failed=1, not_started=1, interrupted=False),
    ]
    return plan, events


def test_json_shape(capsys):
    plan, events = _json_events()
    _feed(batch_output(Mode.JSON, plan, verbose=False), events)
    out, err = capsys.readouterr()
    body = json.loads(out)  # exactly one object
    assert err == ""
    assert body["target"] == "webp"
    assert body["summary"] == {"converted": 1, "skipped": 1, "failed": 1, "not_started": 1}
    assert [i["status"] for i in body["items"]] == [
        "converted",
        "skipped",
        "failed",
        "not_started",
    ]
    first = body["items"][0]
    assert first["source"] == str(ROOT / "a.png")
    assert first["output"] == str(ROOT / "a.webp")
    assert first["converter"] == "image"
    assert first["dropped"] == ["lossless"]
    assert first["renamed_from"] is None
    assert (first["input_size"], first["output_size"]) == (1000, 620)
    assert body["items"][2]["code"] == "invalid_input"
    assert body["items"][2]["message"] == "boom"
    assert set(first) == {
        "source",
        "output",
        "status",
        "converter",
        "code",
        "message",
        "dropped",
        "renamed_from",
        "input_size",
        "output_size",
        "seconds",
        "trashed",
        "report",
    }


def test_json_same_shape_for_one_item(capsys):
    plan = _plan([_item("a.png")])
    events = [
        _converted(0, plan),
        BatchFinished(converted=1, skipped=0, failed=0, not_started=0, interrupted=False),
    ]
    _feed(batch_output(Mode.JSON, plan, verbose=False), events)
    body = json.loads(capsys.readouterr().out)
    assert len(body["items"]) == 1
    assert body["items"][0]["status"] == "converted"
    assert body["summary"]["converted"] == 1


def test_quiet_prints_only_problems(capsys):
    plan, events = _mixed()
    _feed(batch_output(Mode.QUIET, plan, verbose=False), events)
    out, err = capsys.readouterr()
    assert out == ""
    assert err.splitlines() == [
        "  skipped  doc.pdf  pdf -> webp is not supported",
        "  failed   bad.png  truncated file",
    ]


def test_quiet_is_silent_on_success(capsys):
    plan = _plan([_item("a.png")])
    events = [
        _converted(0, plan),
        BatchFinished(converted=1, skipped=0, failed=0, not_started=0, interrupted=False),
    ]
    _feed(batch_output(Mode.QUIET, plan, verbose=False), events)
    assert capsys.readouterr() == ("", "")


def _rich(plan, console, **kw):
    return RichOutput(plan, verbose=kw.pop("verbose", False), console=console, delay=0, **kw)


def test_rich_colours_growth_yellow():
    console = Console(record=True, force_terminal=True, width=100)
    plan = _plan([_item("a.png"), _item("b.png")])
    events = [
        ItemStarted(index=0, src=plan.items[0].src),
        _converted(0, plan, out=1120),
        _converted(1, plan, out=620),
        BatchFinished(converted=2, skipped=0, failed=0, not_started=0, interrupted=False),
    ]
    _feed(_rich(plan, console), events)
    styled = console.export_text(styles=True, clear=False)
    assert "\x1b[33m+12%" in styled
    assert "\x1b[32m-38%" in styled
    text = console.export_text()
    assert "✓ a.png" in text
    assert "→ a.webp" in text
    assert "2 converted, 0 skipped, 0 failed in " in text
    assert " · 2.0 kB → 1.7 kB (-13%)" in text


def test_rich_problems_and_hint_and_bars_are_transient():
    console = Console(record=True, force_terminal=True, width=100)
    plan, events = _mixed()
    events.insert(1, ItemStarted(index=0, src=plan.items[0].src))
    _feed(_rich(plan, console), events)
    text = console.export_text()
    assert "↷ doc.pdf" in text
    assert "✗ bad.png  truncated file" in text
    assert "  failed   bad.png  truncated file" in text
    assert "Converting to webp" not in text.splitlines()[-1]
    assert text.splitlines()[-1].startswith("1 failed. Fix it, then convert only what is missing:")


def test_plain_non_ascii_on_cp1252_pipe(monkeypatch):
    name = f"{UNICODE_NAME}.png"
    plan = _plan([_item(name)])
    events = [
        _converted(0, plan),
        BatchFinished(converted=1, skipped=0, failed=0, not_started=0, interrupted=False),
    ]
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict", write_through=True)
    monkeypatch.setattr(sys, "stdout", stream)
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events)
    assert b"converted" in raw.getvalue()


def test_factory_returns_one_class_per_mode():
    plan = _plan([_item("a.png")])
    kinds = {mode: type(batch_output(mode, plan, verbose=False)).__name__ for mode in Mode}
    assert kinds == {
        Mode.RICH: "RichOutput",
        Mode.PLAIN: "PlainOutput",
        Mode.JSON: "JsonOutput",
        Mode.QUIET: "QuietOutput",
    }
    assert bo.LINES_UP_TO == 200


class _FakeTimer:
    """A timer that never runs by itself: the test calls `fire` when the delay has elapsed."""

    def __init__(self, delay, callback):
        self.delay = delay
        self.callback = callback
        self.daemon = False
        self.started = False
        self.cancelled = False

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True

    def fire(self):
        if not self.cancelled:
            self.callback()


def _timed(plan):
    screen = io.StringIO()
    console = Console(file=screen, force_terminal=True, width=100)
    timers = []

    def make(delay, callback):
        timers.append(_FakeTimer(delay, callback))
        return timers[-1]

    return RichOutput(plan, verbose=False, console=console, delay=0.3, timer=make), screen, timers


def test_rich_bars_appear_when_the_delay_elapses_without_progress_events():
    plan = _plan([_item("slow.png")])
    out, screen, timers = _timed(plan)
    out(ItemStarted(index=0, src=plan.items[0].src))
    assert [(t.delay, t.started) for t in timers] == [(0.3, True)]
    assert "Converting to webp" not in screen.getvalue()
    timers[0].fire()
    assert "Converting to webp" in screen.getvalue()
    assert "slow.png" in screen.getvalue()
    out(_converted(0, plan))
    out(BatchFinished(converted=1, skipped=0, failed=0, not_started=0, interrupted=False))
    out.close(COMMAND)


def test_rich_fast_batch_never_flashes_bars():
    plan = _plan([_item("a.png")])
    out, screen, timers = _timed(plan)
    out(ItemStarted(index=0, src=plan.items[0].src))
    out(_converted(0, plan))
    out(BatchFinished(converted=1, skipped=0, failed=0, not_started=0, interrupted=False))
    out.close(COMMAND)
    assert timers[0].cancelled
    timers[0].fire()  # a timer that fires anyway after close must not show anything
    assert "Converting to webp" not in screen.getvalue()


def test_plain_fail_fast_stop_hint(capsys):
    plan = _plan([_item("a.png"), _item("b.png"), _item("c.png")])
    events = [
        _finished(0, "failed", code="x", message="boom"),
        _finished(1, "not_started", input_size=None),
        _finished(2, "not_started", input_size=None),
        BatchFinished(converted=0, skipped=0, failed=1, not_started=2, interrupted=False),
    ]
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events)
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith("Stopped at 1/3. Rerun to continue: ")


def test_notes_only_for_converted_items(capsys):
    items = [
        _item("a.png", dropped=("lossless",), renamed_from=ROOT / "a.webp"),
        _item("b.png", dropped=("lossless",), renamed_from=ROOT / "b.webp"),
    ]
    plan = _plan(items)
    events = [
        _converted(0, plan),
        _finished(1, "failed", code="x", message="boom"),
        BatchFinished(converted=1, skipped=0, failed=1, not_started=0, interrupted=False),
    ]
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events)
    out = capsys.readouterr().out
    assert "  --lossless not used for: a.png" in out.splitlines()
    assert "b.webp is taken" not in out


def test_rich_zero_change_is_not_coloured():
    console = Console(record=True, force_terminal=True, width=100)
    plan = _plan([_item("a.png")])
    events = [
        _converted(0, plan, out=1000),
        BatchFinished(converted=1, skipped=0, failed=0, not_started=0, interrupted=False),
    ]
    _feed(_rich(plan, console), events)
    styled = console.export_text(styles=True, clear=False)
    assert "\x1b[33m0%" not in styled
    assert "\x1b[32m0%" not in styled


def _failed_hint(command, capsys):
    plan = _plan([_item("a.png")])
    events = [
        _finished(0, "failed", code="x", message="boom"),
        BatchFinished(converted=0, skipped=0, failed=1, not_started=0, interrupted=False),
    ]
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events, command)
    return capsys.readouterr().out.splitlines()[-1]


def test_hint_swaps_overwrite_for_skip_existing(capsys):
    last = _failed_hint([*COMMAND, "--overwrite", "-j", "2"], capsys)
    assert last.endswith(" ".join([*COMMAND, "-j", "2", "--skip-existing"]))


def test_hint_keeps_update_as_it_is(capsys):
    last = _failed_hint([*COMMAND, "--update"], capsys)
    assert last.endswith(": " + " ".join([*COMMAND, "--update"]))


def test_hint_fallback_follows_the_existing_flag(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "40")
    assert _failed_hint(["convertly", "x" * 60, "--update"], capsys).endswith(": the same command")
    assert _failed_hint(["convertly", "x" * 60, "--overwrite"], capsys).endswith(
        ": the same command with --skip-existing instead of --overwrite"
    )


def test_rich_reads_the_todo_list_once(monkeypatch):
    plan = _plan([_item(f"a{n}.png") for n in range(20)])
    todo = BatchPlan.todo.fget
    calls = []

    def counted(self):
        calls.append(1)
        return todo(self)

    monkeypatch.setattr(BatchPlan, "todo", property(counted))
    events = [_converted(n, plan) for n in range(20)]
    events.append(
        BatchFinished(converted=20, skipped=0, failed=0, not_started=0, interrupted=False)
    )
    _feed(_rich(plan, Console(file=io.StringIO())), events)
    assert len(calls) == 1


def _trashed_run(count):
    plan = _plan([_item(f"a{n}.png") for n in range(2)])
    events = []
    for n in range(2):
        done = _converted(n, plan)
        events.append(done.model_copy(update={"trashed": n < count}))
    events.append(BatchFinished(converted=2, skipped=0, failed=0, not_started=0, interrupted=False))
    return plan, events


def test_summary_counts_trashed(capsys):
    for count, text in [(2, " - 2 originals moved to trash"), (1, " - 1 original moved to trash")]:
        plan, events = _trashed_run(count)
        _feed(batch_output(Mode.PLAIN, plan, verbose=False), events)
        summary = next(
            line for line in capsys.readouterr().out.splitlines() if " converted, " in line
        )
        assert summary.endswith(text)


def test_summary_without_trash_says_nothing_about_it(capsys):
    plan, events = _trashed_run(0)
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events)
    assert "trash" not in capsys.readouterr().out


def test_rich_summary_counts_trashed():
    plan, events = _trashed_run(2)
    console = Console(record=True, force_terminal=True, width=100)
    out = RichOutput(plan, verbose=False, console=console, out=console, delay=0)
    _feed(out, events)
    assert "· 2 originals moved to trash" in console.export_text()


def _in_place_stopped(same_format):
    items = []
    for name in ("a.webp", "b.webp") if same_format else ("a.png", "b.png"):
        item = _item(name)
        output = item.src if same_format else item.src.with_suffix(".webp")
        items.append(replace(item, output=output, in_place=True))
    plan = BatchPlan(target="webp", items=tuple(items), in_place=True)
    events = [
        ItemStarted(index=0, src=plan.items[0].src),
        _converted(0, plan).model_copy(update={"trashed": True}),
        _finished(1, "not_started"),
        BatchFinished(converted=1, skipped=0, failed=0, not_started=1, interrupted=True),
    ]
    return plan, events


def test_hint_after_in_place_same_format_never_reencodes_again(capsys):
    plan, events = _in_place_stopped(same_format=True)
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events, [*COMMAND, "--replace"])
    hint = capsys.readouterr().out.splitlines()[-1]
    assert "--skip-existing" not in hint
    assert hint == (
        "Stopped at 1/2. A rerun would re-encode the 1 file already done again; "
        "convert only the files not converted."
    )


def test_hint_after_in_place_other_format_reruns_the_command(capsys):
    plan, events = _in_place_stopped(same_format=False)
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events, [*COMMAND, "--replace"])
    hint = capsys.readouterr().out.splitlines()[-1]
    assert hint.startswith("Stopped at 1/2. Rerun to continue: ")


def _reported():
    plan = _plan([_item("a.png")])
    report = WebpReport(original_size=1000, new_size=620, mode="lossy", quality=78, ssim=0.973)
    event = _converted(0, plan).model_copy(update={"report": report})
    return plan, [
        event,
        BatchFinished(converted=1, skipped=0, failed=0, not_started=0, interrupted=False),
    ]


def test_batch_line_shows_report(capsys):
    plan, events = _reported()
    _feed(batch_output(Mode.PLAIN, plan, verbose=False), events)
    assert "converted a.png -> a.webp  -38%, lossy, quality 78, SSIM 0.973" in (
        capsys.readouterr().out
    )


def test_batch_json_item_has_report(capsys):
    plan, events = _reported()
    _feed(batch_output(Mode.JSON, plan, verbose=False), events)
    report = json.loads(capsys.readouterr().out)["items"][0]["report"]
    assert report["kind"] == "webp"
    assert report["saved_percent"] == 38.0
    assert report["quality"] == 78


def test_batch_rich_line_shows_report():
    plan, events = _reported()
    out = io.StringIO()
    _feed(_rich(plan, Console(file=out, force_terminal=False, width=120)), events)
    assert "lossy, quality 78, SSIM 0.973" in out.getvalue()
