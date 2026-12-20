from typing import override

import pytest

from convertly_core.engine.jobs import Job, run_job
from convertly_core.errors import ConversionCancelledError
from convertly_core.framework import registry
from convertly_core.framework.cancel import cancel_scope, raise_if_cancelled
from convertly_core.framework.converter import Converter
from convertly_core.framework.models import ConverterOutput

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def test_without_a_scope_nothing_is_cancelled():
    raise_if_cancelled()


def test_a_scope_with_no_check_never_cancels():
    with cancel_scope(None):
        raise_if_cancelled()


def test_a_true_check_raises_cancelled():
    with cancel_scope(lambda: True), pytest.raises(ConversionCancelledError) as exc:
        raise_if_cancelled()
    assert exc.value.code == "cancelled"


def test_the_scope_ends_with_the_block():
    with cancel_scope(lambda: True):
        pass
    raise_if_cancelled()


class Stepper(Converter):
    name = "stepper"
    sources = frozenset({"png"})
    targets = frozenset({"jpg"})

    @override
    def _convert(self, src, source, target, work_dir):
        self.report_progress(0.5, "half")
        out = work_dir / "o.jpg"
        out.write_bytes(b"x")
        return ConverterOutput(files=[out])


def test_report_progress_raises_when_cancelled(tmp_path):
    with cancel_scope(lambda: True), pytest.raises(ConversionCancelledError):
        Stepper().run(tmp_path / "in.png", "png", "jpg", tmp_path)
    assert not (tmp_path / "o.jpg").exists()


@pytest.fixture
def src(tmp_path):
    p = tmp_path / "in" / "photo.png"
    p.parent.mkdir()
    p.write_bytes(PNG)
    return p


@pytest.fixture
def stepper(isolated_registry):  # noqa: ARG001
    registry.register(Stepper)


def job_for(src, tmp_path):
    return Job(conversion_id="c1", source=src, target="jpg", out_dir=tmp_path / "out")


@pytest.mark.usefixtures("stepper")
def test_run_job_without_a_check_never_cancels(src, tmp_path):
    assert run_job(job_for(src, tmp_path)).output.is_file()


@pytest.mark.usefixtures("stepper")
def test_run_job_stops_when_its_check_says_so(src, tmp_path):
    with pytest.raises(ConversionCancelledError):
        run_job(job_for(src, tmp_path), cancelled=lambda: True)
    assert not (tmp_path / "out" / "photo.jpg").exists()


@pytest.mark.usefixtures("stepper")
def test_run_job_checks_before_placing_the_output(src, tmp_path):
    calls = iter([False, False, True])  # before the converter, its progress report, the output

    with pytest.raises(ConversionCancelledError):
        run_job(job_for(src, tmp_path), cancelled=lambda: next(calls))
    assert not (tmp_path / "out" / "photo.jpg").exists()


@pytest.mark.usefixtures("stepper")
def test_run_job_leaves_no_scope_behind(src, tmp_path):
    with pytest.raises(ConversionCancelledError):
        run_job(job_for(src, tmp_path), cancelled=lambda: True)
    raise_if_cancelled()
