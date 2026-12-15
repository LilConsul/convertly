import json
from typing import TYPE_CHECKING

import pytest

from convertly_cli.common.output import (
    Failure,
    Mode,
    Outcome,
    Printer,
    ProgressRecorder,
    choose_mode,
    human_size,
    progress,
    result_line,
)
from convertly_core import ConversionPlan, ConversionResult, Progress
from convertly_core.errors import ErrorDetail
from convertly_core.framework.models import WebpReport

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("kw", "mode"),
    [
        ({"json": True, "quiet": True, "isatty": True}, Mode.JSON),
        ({"quiet": True, "isatty": True}, Mode.QUIET),
        ({"isatty": False}, Mode.PLAIN),
        ({"isatty": True, "env": {"NO_COLOR": "1"}}, Mode.PLAIN),
        ({"isatty": True, "no_color": True}, Mode.PLAIN),
        ({"isatty": True}, Mode.RICH),
    ],
)
def test_choose_mode(kw, mode):
    base = {"json": False, "quiet": False, "no_color": False, "isatty": False, "env": {}}
    assert choose_mode(**(base | kw)) == mode


def test_empty_no_color_does_not_disable_colour():
    mode = choose_mode(json=False, quiet=False, no_color=False, isatty=True, env={"NO_COLOR": ""})
    assert mode == Mode.RICH


@pytest.mark.parametrize(
    ("n", "text"),
    [
        (0, "0 B"),
        (999, "999 B"),
        (1_200, "1.2 kB"),
        (340_000, "340 kB"),
        (1_200_000, "1.2 MB"),
        (99_900, "99.9 kB"),
        (999_950, "1.0 MB"),
        (999_999_999, "1.0 GB"),
        (2_500_000_000, "2.5 GB"),
    ],
)
def test_human_size(n, text):
    assert human_size(n) == text


def _outcome(
    tmp_path: Path,
    *,
    result: ConversionResult | None = None,
    input_size: int = 1_200_000,
    output_size: int = 340_000,
    stages: dict[str, float] | None = None,
) -> Outcome:
    default = ConversionResult(
        output=tmp_path / "photo.png",
        source_format="jpg",
        target_format="png",
        converter="image",
    )
    return Outcome(
        result=result or default,
        src=tmp_path / "photo.jpg",
        input_size=input_size,
        output_size=output_size,
        seconds=0.42,
        stages=stages or {},
    )


def test_result_line_plain_and_rich(tmp_path):
    o = _outcome(tmp_path)
    assert result_line(o, Mode.PLAIN) == "photo.jpg -> photo.png  1.2 MB -> 340 kB (-72%)  0.4 s"
    assert result_line(o, Mode.RICH).startswith("✓ photo.jpg → photo.png")


def test_result_line_shows_growth_and_zip(tmp_path):
    grown = _outcome(tmp_path, input_size=1_000, output_size=1_120)
    assert "(+12%)" in result_line(grown, Mode.PLAIN)
    zip_result = ConversionResult(
        output=tmp_path / "pages.zip",
        files=["a.png", "b.png", "c.png"],
        source_format="pdf",
        target_format="png",
        converter="pdf",
    )
    zipped = _outcome(tmp_path, result=zip_result)
    assert result_line(zipped, Mode.PLAIN).endswith("0.4 s, 3 files zipped")


def test_json_failure_shape(capsys):
    with pytest.raises(SystemExit) as info:
        Printer(Mode.JSON).fail(Failure("unsupported", "unknown format 'jepg'", [], ["jpg"], None))
    assert info.value.code == 2
    body = json.loads(capsys.readouterr().out)
    assert body == {
        "error": {
            "code": "unsupported",
            "message": "unknown format 'jepg'",
            "errors": [],
            "suggestions": ["jpg"],
        }
    }


def test_json_failure_serializes_error_locations(capsys):
    detail = ErrorDetail(loc=("options", "quality"), msg="too big", type="less_than")
    with pytest.raises(SystemExit):
        Printer(Mode.JSON).fail(Failure("invalid_options", "bad", [detail], [], None))
    errors = json.loads(capsys.readouterr().out)["error"]["errors"]
    assert errors == [{"loc": ["options", "quality"], "msg": "too big", "type": "less_than"}]


def test_plain_failure_has_no_escapes(capsys):
    with pytest.raises(SystemExit):
        Printer(Mode.PLAIN).fail(
            Failure("usage", "--to needs a format.", [], ["png"], "photo.jpg (jpg) can become: png")
        )
    err = capsys.readouterr().err
    assert "\x1b[" not in err
    assert err.startswith("Error: --to needs a format.")


def test_failure_exit_status_follows_code():
    with pytest.raises(SystemExit) as info:
        Printer(Mode.PLAIN).fail(Failure("missing_tool", "no ffmpeg", [], [], None))
    assert info.value.code == 5


def test_rich_failure_prints_message_without_escapes(capsys):
    with pytest.raises(SystemExit):
        Printer(Mode.RICH).fail(Failure("error", "[bold]not markup[/bold]", [], [], None))
    assert "[bold]not markup[/bold]" in capsys.readouterr().err


def test_plan_plain_lines(capsys, tmp_path):
    plan = ConversionPlan(
        source_format="jpg",
        target_format="png",
        converter="image",
        options={"quality": 80, "strip_metadata": True},
        output=tmp_path / "photo.png",
    )
    Printer(Mode.PLAIN).plan(plan)
    assert capsys.readouterr().out.splitlines() == [
        "converter: image",
        "options: quality=80, strip_metadata=true",
        f"output: {tmp_path / 'photo.png'}",
    ]


def test_plan_json(capsys, tmp_path):
    plan = ConversionPlan("jpg", "png", "image", {"quality": 80}, tmp_path / "photo.png")
    Printer(Mode.JSON).plan(plan)
    body = json.loads(capsys.readouterr().out)
    assert body["output"] == str(tmp_path / "photo.png")
    assert body["options"] == {"quality": 80}


def test_quiet_prints_nothing(capsys, tmp_path):
    printer = Printer(Mode.QUIET)
    printer.success(_outcome(tmp_path), verbose=True)
    printer.note("hello")
    assert capsys.readouterr() == ("", "")


def test_success_json_is_exactly_the_conversion_result(capsys, tmp_path):
    o = _outcome(tmp_path, stages={"encode": 0.25})
    Printer(Mode.JSON).success(o, verbose=True)
    stdout = capsys.readouterr().out
    body = json.loads(stdout)
    assert body == o.result.model_dump(mode="json")
    assert set(body) == set(o.result.model_dump(mode="json"))
    assert ConversionResult.model_validate_json(stdout) == o.result


def test_success_json_has_no_sizes_or_timing(capsys, tmp_path):
    Printer(Mode.JSON).success(_outcome(tmp_path), verbose=True)
    body = json.loads(capsys.readouterr().out)
    assert not {"input_size", "output_size", "seconds", "stages"} & body.keys()


def test_verbose_success_lists_stages_on_stderr(capsys, tmp_path):
    o = _outcome(tmp_path, stages={"encode": 0.25})
    Printer(Mode.PLAIN).success(o, verbose=True)
    captured = capsys.readouterr()
    assert captured.out.startswith("photo.jpg -> photo.png")
    assert "  encode 0.2 s" in captured.err


def test_note_is_silent_in_json(capsys):
    Printer(Mode.JSON).note("hello")
    assert capsys.readouterr() == ("", "")


def test_progress_records_stage_durations_with_fake_clock():
    now = [0.0]
    recorder = ProgressRecorder(clock=lambda: now[0])
    recorder(Progress(0.0, "decode"))
    now[0] = 1.5
    recorder(Progress(0.5, "encode"))
    now[0] = 2.0
    recorder(Progress(1.0, "encode"))
    now[0] = 2.25
    recorder.finish()
    assert recorder.stages == {"decode": 1.5, "encode": 0.75}


@pytest.mark.parametrize("mode", [Mode.PLAIN, Mode.JSON, Mode.QUIET, Mode.RICH])
def test_progress_yields_recorder_in_every_mode(mode):
    with progress(mode) as report:
        report(Progress(0.5, "encode"))
    assert isinstance(report, ProgressRecorder)
    assert "encode" in report.stages


def test_result_line_says_one_file_zipped(tmp_path):
    one = ConversionResult(
        output=tmp_path / "pages.zip",
        files=["a.png"],
        source_format="pdf",
        target_format="png",
        converter="pdf",
    )
    line = result_line(_outcome(tmp_path, result=one), Mode.PLAIN)
    assert line.endswith("0.4 s, 1 file zipped")


def test_result_line_appends_report(tmp_path):
    report = WebpReport(
        original_size=1_200_000, new_size=340_000, mode="lossy", quality=78, ssim=0.973
    )
    result = ConversionResult(
        output=tmp_path / "photo.webp",
        source_format="jpg",
        target_format="webp",
        converter="webp",
        report=report,
    )
    line = result_line(_outcome(tmp_path, result=result), Mode.PLAIN)
    assert line.endswith("(-72%)  0.4 s, lossy, quality 78, SSIM 0.973")


def test_result_line_prints_zero_change_without_a_sign(tmp_path):
    assert "(0%)" in result_line(
        _outcome(tmp_path, input_size=100_000, output_size=100_200), Mode.PLAIN
    )
