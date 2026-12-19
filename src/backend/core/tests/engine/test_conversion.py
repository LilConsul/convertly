import contextlib
import sys
import threading
import traceback
import zipfile

import pytest
from pydantic import ValidationInfo, field_validator

from convertly_core import errors
from convertly_core.core_settings import CoreSettings
from convertly_core.engine import conversion as engine
from convertly_core.framework import registry
from convertly_core.framework.models import ConverterOutput, WebpReport
from convertly_core.framework.options import Quality
from convertly_core.framework.progress import Progress

pytestmark = pytest.mark.usefixtures("isolated_registry")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def src(tmp_path):
    p = tmp_path / "photo.png"
    p.write_bytes(PNG)
    return p


def write(content):
    def body(self, _src, target, work_dir):
        out = work_dir / f"x.{target}"
        out.write_bytes(content(self) if callable(content) else content)
        return ConverterOutput(files=[out])

    return body


def multi(_self, _src, target, work_dir):
    files = []
    for i in (1, 2, 3):
        f = work_dir / f"p{i}.{target}"
        f.write_bytes(b"page")
        files.append(f)
    return ConverterOutput(files=files)


def boom(_self, _src, _target, _work_dir):
    raise RuntimeError("boom")


def test_convert_next_to_source(src, make_converter):
    registry.register(make_converter("dummy", {"png"}, {"jpg"}, body=write(b"jpg")))
    result = engine.convert(src, "JPEG")
    assert result.output == src.parent / "photo.jpg"
    assert result.output.read_bytes() == b"jpg"
    assert (result.source_format, result.target_format, result.converter) == (
        "png",
        "jpg",
        "dummy",
    )


def test_out_dir_created(src, tmp_path, make_converter):
    registry.register(make_converter("dummy", {"png"}, {"jpg"}))
    result = engine.convert(src, "jpg", out_dir=tmp_path / "new" / "dir")
    assert result.output == tmp_path / "new" / "dir" / "photo.jpg"


def test_string_options(src, make_converter):
    registry.register(
        make_converter(
            "q",
            {"png"},
            {"jpg"},
            fields={"quality": (Quality, 75)},
            body=write(lambda self: str(self.quality).encode()),
        )
    )
    result = engine.convert(src, "jpg", {"quality": "50"}, options_are_strings=True)
    assert result.output.read_bytes() == b"50"


def test_context_passed_to_validators(src, make_converter):
    class Ctx(make_converter("ctx", {"png"}, {"jpg"}, fields={"flag": (bool, False)})):
        @field_validator("flag")
        @classmethod
        def _ctx(cls, v, info: ValidationInfo):
            assert info.context == {"source": "png", "target": "jpg"}
            return v

    registry.register(Ctx)
    engine.convert(src, "jpg", {"flag": True})


def test_unknown_option(src, make_converter):
    registry.register(make_converter("dummy", {"png"}, {"jpg"}))
    with pytest.raises(errors.InvalidOptionsError) as exc:
        engine.convert(src, "jpg", {"bogus": 1})
    assert exc.value.errors[0]["loc"] == ("bogus",)


def test_invalid_options_never_leak_password(src, make_converter):
    registry.register(
        make_converter(
            "locked",
            {"png"},
            {"jpg"},
            fields={"password": (str | None, None), "quality": (Quality, 75)},
        )
    )
    with pytest.raises(errors.InvalidOptionsError) as exc:
        engine.convert(src, "jpg", {"password": "hunter2", "quality": 500})
    assert "hunter2" not in str(exc.value)
    assert "hunter2" not in repr(exc.value.errors)


def test_password_not_reachable_through_error_context(src, make_converter):
    registry.register(
        make_converter("locked", {"png"}, {"jpg"}, fields={"password": (str | None, None)})
    )
    secret = "".join(["hun", "ter", "2"])  # not a literal, so tracebacks cannot quote it
    with pytest.raises(errors.InvalidOptionsError) as exc:
        engine.convert(src, "jpg", {"password": 12345678, "bogus": secret})
    err = exc.value
    assert err.__context__ is None
    assert err.__cause__ is None
    assert secret not in "".join(traceback.format_exception(err, chain=True))


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (("photo.png", "mp3"), errors.UnsupportedConversionError),
        (("photo.png", "xyz"), errors.UnsupportedConversionError),
        (("missing.png", "jpg"), errors.InvalidInputError),
    ],
)
def test_argument_errors(src, make_converter, args, error):
    registry.register(make_converter("dummy", {"png"}, {"jpg"}))
    with pytest.raises(error):
        engine.convert(src.parent / args[0], args[1])


def test_input_too_large(src, use_core_settings, make_converter):
    use_core_settings(CoreSettings(max_input_size=10))
    registry.register(make_converter("dummy", {"png"}, {"jpg"}))
    with pytest.raises(errors.InputTooLargeError):
        engine.convert(src, "jpg")


def test_output_exists_and_overwrite(src, make_converter):
    registry.register(make_converter("dummy", {"png"}, {"jpg"}, body=write(b"new")))
    (src.parent / "photo.jpg").write_bytes(b"old")
    with pytest.raises(errors.OutputExistsError):
        engine.convert(src, "jpg")
    assert (src.parent / "photo.jpg").read_bytes() == b"old"
    assert engine.convert(src, "jpg", overwrite=True).output.read_bytes() == b"new"


def test_same_format_writes_a_numbered_copy(src, make_converter):
    registry.register(make_converter("same", {"png"}, {"png"}, body=write(PNG + b"!")))
    first = engine.convert(src, "png").output
    assert first.name == "photo-1.png"
    assert src.read_bytes() == PNG
    assert engine.convert(src, "png").output.name == "photo-2.png"


def test_same_format_with_overwrite_keeps_the_input(src, make_converter):
    registry.register(make_converter("same", {"png"}, {"png"}, body=write(PNG + b"!")))
    assert engine.convert(src, "png", overwrite=True).output.name == "photo-1.png"
    assert src.read_bytes() == PNG
    assert engine.plan_conversion(src, "png", overwrite=True).output.name == "photo-2.png"


def test_name_on_the_input_with_overwrite_keeps_the_input(src, make_converter):
    registry.register(make_converter("dummy", {"png"}, {"jpg"}, body=write(b"new")))
    out = engine.convert(src, "jpg", overwrite=True, name=src.name).output
    assert out == src.with_name("photo-1.png")
    assert (src.read_bytes(), out.read_bytes()) == (PNG, b"new")


def test_same_format_into_another_folder_keeps_the_name(src, make_converter, tmp_path):
    registry.register(make_converter("same", {"png"}, {"png"}, body=write(PNG + b"!")))
    out = tmp_path / "out"
    assert engine.convert(src, "png", out_dir=out).output == out / "photo.png"


def test_plan_names_the_numbered_copy(src, make_converter):
    registry.register(make_converter("same", {"png"}, {"png"}, body=write(PNG + b"!")))
    planned = engine.plan_conversion(src, "png").output
    assert planned == engine.convert(src, "png").output


def test_output_exists_message_has_no_flag_name(src, make_converter):
    registry.register(make_converter("dummy", {"png"}, {"jpg"}))
    (src.parent / "photo.jpg").write_bytes(b"old")
    with pytest.raises(errors.OutputExistsError, match=r"already exists$"):
        engine.convert(src, "jpg")


def test_failed_placement_keeps_existing_file(src, make_converter, monkeypatch):
    registry.register(make_converter("same", {"png"}, {"png"}, body=write(PNG + b"!")))

    def broken_copy(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(engine.shutil, "copyfile", broken_copy)
    with pytest.raises(errors.ConversionFailedError):
        engine.convert(src, "png", overwrite=True)
    assert src.read_bytes() == PNG
    assert sorted(p.name for p in src.parent.iterdir()) == ["photo.png"]


@pytest.mark.parametrize(
    ("target", "compression"),
    [("gif", zipfile.ZIP_STORED), ("txt", zipfile.ZIP_DEFLATED)],
)
def test_multiple_outputs_zipped(src, make_converter, target, compression):
    registry.register(make_converter("multi", {"png"}, {target}, body=multi))
    result = engine.convert(src, target)
    assert result.output == src.parent / "photo.zip"
    assert result.files == [f"p1.{target}", f"p2.{target}", f"p3.{target}"]
    with zipfile.ZipFile(result.output) as z:
        assert {i.compress_type for i in z.infolist()} == {compression}


def test_failure_wrapped(src, make_converter):
    registry.register(make_converter("boom", {"png"}, {"jpg"}, body=boom))
    with pytest.raises(errors.ConversionFailedError):
        engine.convert(src, "jpg")


@pytest.mark.parametrize("body", [write(b"ok"), boom])
def test_work_dir_removed_on_failure(src, tmp_path, use_core_settings, make_converter, body):
    work = tmp_path / "work"
    use_core_settings(CoreSettings(temp_dir=work))
    registry.register(make_converter("w", {"png"}, {"jpg"}, body=body))
    with contextlib.suppress(errors.ConversionFailedError):
        engine.convert(src, "jpg")
    assert list(work.iterdir()) == []


def test_unreadable_input_is_a_convertly_error(src, make_converter, monkeypatch):
    registry.register(make_converter("dummy", {"png"}, {"jpg"}))

    def denied(_path):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("convertly_core.engine.conversion.detect_format", denied)
    with pytest.raises(errors.InvalidInputError):
        engine.convert(src, "jpg")


def test_out_dir_that_is_a_file_is_a_convertly_error(src, tmp_path, make_converter):
    registry.register(make_converter("dummy", {"png"}, {"jpg"}))
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    with pytest.raises(errors.ConvertlyError):
        engine.convert(src, "jpg", out_dir=blocker)


def test_progress_start_converter_steps_done(src, make_converter):
    def body(self, _src, target, work_dir):
        self.report_progress(0.5, "work")
        return write(b"x")(self, _src, target, work_dir)

    registry.register(make_converter("dummy", {"png"}, {"jpg"}, body=body))
    seen = []
    engine.convert(src, "jpg", progress=seen.append)
    assert seen == [Progress(0.0, "start"), Progress(0.5, "work"), Progress(1.0, "done")]


def test_no_done_progress_on_failure(src, make_converter):
    registry.register(make_converter("dummy", {"png"}, {"jpg"}, body=boom))
    seen = []
    with pytest.raises(errors.ConversionFailedError):
        engine.convert(src, "jpg", progress=seen.append)
    assert seen == [Progress(0.0, "start")]


@pytest.mark.parametrize("failing_stage", ["start", "work", "done"])
def test_a_failing_progress_callback_never_fails_the_conversion(
    src, make_converter, caplog, failing_stage
):
    def body(self, _src, target, work_dir):
        self.report_progress(0.5, "work")
        return write(b"x")(self, _src, target, work_dir)

    registry.register(make_converter("dummy", {"png"}, {"jpg"}, body=body))
    seen = []

    def flaky(report):
        seen.append(report.stage)
        if report.stage == failing_stage:
            raise ConnectionError("progress store is down")

    result = engine.convert(src, "jpg", progress=flaky)

    assert result.output.read_bytes() == b"x"
    assert seen == ["start", "work", "done"]
    assert "progress" in caplog.text.lower()


def test_unknown_target_suggests(src):
    with pytest.raises(errors.UnsupportedConversionError) as info:
        engine.convert(src, "jepg")
    assert info.value.suggestions[0] == "jpg"


def test_convert_uses_given_name(src, make_converter):
    registry.register(make_converter("dummy", {"png"}, {"jpg"}, body=write(b"jpg")))
    result = engine.convert(src, "jpg", name="small.jpg")
    assert result.output == src.parent / "small.jpg"
    assert result.output.read_bytes() == b"jpg"


def test_several_outputs_zip_under_given_stem(src, make_converter):
    registry.register(make_converter("multi", {"png"}, {"gif"}, body=multi))
    result = engine.convert(src, "gif", name="pages.gif")
    assert result.output == src.parent / "pages.zip"
    with zipfile.ZipFile(result.output) as z:
        assert z.namelist() == ["p1.gif", "p2.gif", "p3.gif"]


@pytest.mark.parametrize("name", ["a/b.jpg", "a\\b.jpg", "../b.jpg"])
def test_name_must_not_be_a_path(src, make_converter, name):
    registry.register(make_converter("dummy", {"png"}, {"jpg"}, body=write(b"jpg")))
    with pytest.raises(errors.InvalidOptionsError, match="not a path"):
        engine.convert(src, "jpg", name=name)
    assert [p.name for p in src.parent.iterdir()] == ["photo.png"]


def test_result_carries_converter_report(make_converter, src):
    report = WebpReport(original_size=1200, new_size=410, mode="lossy", quality=78, ssim=0.9731)

    def body(_self, _src, target, work_dir):
        out = work_dir / f"x.{target}"
        out.write_bytes(b"data")
        return ConverterOutput(files=[out], report=report)

    registry.register(make_converter("reporting", {"png"}, {"jpg"}, body=body))
    result = engine.convert(src, "jpg")
    assert result.report == report
    assert result.summary().endswith("lossy, quality 78, SSIM 0.973")


def test_result_without_report(make_converter, src):
    registry.register(make_converter("plain", {"png"}, {"jpg"}, body=write(b"data")))
    result = engine.convert(src, "jpg")
    assert result.report is None
    assert "report" not in result.model_dump()


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows locks an open file")
def test_interrupted_conversion_leaves_no_work_folder(
    src, make_converter, use_core_settings, tmp_path
):
    """Windows keeps the output of a killed program locked for a moment after Ctrl+C."""
    work = tmp_path / "work"
    use_core_settings(CoreSettings(temp_dir=work))

    def interrupted(_self, _src, target, work_dir):
        held = (work_dir / f"half.{target}").open("wb")
        threading.Timer(0.2, held.close).start()
        raise KeyboardInterrupt

    registry.register(make_converter("a", {"png"}, {"jpg"}, body=interrupted))
    with pytest.raises(KeyboardInterrupt):
        engine.convert(src, "jpg")
    assert list(work.iterdir()) == []
