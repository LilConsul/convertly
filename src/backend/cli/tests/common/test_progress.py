import re

from cli.tests.conftest import run, run_main
from convertly_cli.common.output import Mode, progress
from convertly_core.framework.progress import Progress


def test_verbose_lists_stage_times(png):
    out = run(png, "-t", "jpg", "-v").output
    for stage in ("decode", "encode"):
        assert re.search(rf"{stage}\s+\d+\.\d s", out)


def test_log_file_gets_debug(png, tmp_path):
    log = tmp_path / "c.log"
    run(png, "-t", "jpg", "--log-file", log)
    assert log.read_text(encoding="utf-8").strip()


def test_progress_callback_records_stages():
    with progress(Mode.PLAIN) as cb:
        cb(Progress(0.0, "start"))
        cb(Progress(0.5, "encode"))
        cb(Progress(1.0, "done"))
    assert set(cb.stages) >= {"encode"}


def test_log_file_is_released_after_the_run(png, tmp_path):
    log = tmp_path / "c.log"
    assert run_main(png, "-t", "jpg", "--log-file", log).exit_code == 0
    log.unlink()
    log.write_text("reopened", encoding="utf-8")
    assert log.read_text(encoding="utf-8") == "reopened"
