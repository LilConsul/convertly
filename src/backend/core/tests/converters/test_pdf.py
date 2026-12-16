import shutil
import traceback
from pathlib import Path

import pytest
from pydantic import ValidationError

from convertly_core import (
    InputTooLargeError,
    InvalidInputError,
    InvalidOptionsError,
    PasswordRequired,
    WrongPassword,
    convert,
    plan_conversion,
    validate_conversion,
)
from convertly_core.converters.pdf.base import PdfConverter
from convertly_core.converters.pdf.unlock import PdfUnlockConverter
from convertly_core.core_settings import CoreSettings
from convertly_core.engine.jobs import Job, run_job
from convertly_core.framework import registry

pikepdf = pytest.importorskip("pikepdf")
Pdf = pikepdf.Pdf
PasswordError = pikepdf.PasswordError

SAMPLES = Path(__file__).with_name("samples")
USER_PASSWORD = "open-test-password"
OWNER_PASSWORD = "owner-test-password"
WRONG_PASSWORD = "wrong-test-password"


@pytest.mark.parametrize(
    ("sample", "password", "error"),
    [
        ("plain", None, None),
        ("plain", USER_PASSWORD, None),
        ("plain", WRONG_PASSWORD, None),
        ("user-password", None, PasswordRequired),
        ("user-password", USER_PASSWORD, None),
        ("user-password", WRONG_PASSWORD, WrongPassword),
        ("restrictions-only", None, None),
        ("restrictions-only", OWNER_PASSWORD, None),
        ("restrictions-only", WRONG_PASSWORD, WrongPassword),
    ],
)
def test_unlock_real_pdfs(sample, password, error, tmp_path):
    source = tmp_path / "input.pdf"
    original = (SAMPLES / f"{sample}.pdf").read_bytes()
    source.write_bytes(original)
    options = {} if password is None else {"password": password}
    if error is not None:
        with pytest.raises(error) as caught:
            convert(source, "pdf", options)
        assert caught.value.__context__ is None
        assert list(tmp_path.iterdir()) == [source]
    else:
        result = convert(source, "pdf", options)
        assert result.output.name == "input-1.pdf"
        with Pdf.open(result.output) as pdf:
            assert not pdf.is_encrypted
            assert len(pdf.pages) == 1
            assert pdf.pages[0].Contents.read_bytes() == b"0.5 g 20 20 50 50 re f\n"
            assert pdf.allow.extract
            assert pdf.allow.print_highres
    assert source.read_bytes() == original


def test_base_reads_restricted_pdf_and_keeps_its_permissions():
    converter = PdfUnlockConverter()
    with converter.open_pdf(SAMPLES / "restrictions-only.pdf") as pdf:
        assert pdf.is_encrypted
        assert not pdf.allow.extract
        assert not pdf.allow.print_lowres
        assert not pdf.allow.print_highres


def test_page_limit(use_core_settings, tmp_path):
    use_core_settings(CoreSettings(max_pdf_pages=1))
    src = tmp_path / "two.pdf"
    with Pdf.new() as pdf:
        pdf.add_blank_page()
        pdf.add_blank_page()
        pdf.save(src)
    with pytest.raises(InputTooLargeError, match=r"This PDF has 2 pages. The limit is 1."):
        convert(src, "pdf")
    assert not (tmp_path / "two-1.pdf").exists()
    assert convert(SAMPLES / "plain.pdf", "pdf", out_dir=tmp_path).output.is_file()


def test_corrupt_pdf_is_invalid_input(tmp_path):
    src = tmp_path / "corrupt.pdf"
    src.write_bytes(b"%PDF-1.7\ntruncated")
    with pytest.raises(InvalidInputError, match="Cannot read this PDF"):
        convert(src, "pdf", {"password": USER_PASSWORD})


def test_unlock_is_registered_and_the_base_is_not():
    assert registry.find("pdf", "pdf") is PdfUnlockConverter
    assert PdfConverter not in registry.classes()


def test_password_stays_out_of_dumps_errors_and_logs(tmp_path, caplog):
    caplog.set_level("DEBUG")
    src = SAMPLES / "user-password.pdf"
    raw = {"password": USER_PASSWORD}
    converter = PdfUnlockConverter.model_validate(raw)
    checked = validate_conversion("pdf", "pdf", raw)
    plan = plan_conversion(src, "pdf", raw, out_dir=tmp_path)
    job = Job(conversion_id="quoted", source=src, target="pdf", out_dir=tmp_path)
    result = run_job(job, secrets=raw)
    with Pdf.open(result.output) as pdf:
        assert not pdf.is_encrypted
    with Pdf.open(src, password=USER_PASSWORD):
        pass
    with pytest.raises(PasswordError):
        Pdf.open(src)
    with pytest.raises(InvalidOptionsError) as caught:
        validate_conversion("pdf", "pdf", {"password": [USER_PASSWORD]})
    with pytest.raises(ValidationError) as validation:
        PdfUnlockConverter.model_validate({"password": [USER_PASSWORD]})
    rendered = "\n".join(
        [
            repr(converter),
            repr(converter.model_dump()),
            converter.model_dump_json(),
            repr(checked),
            repr(plan),
            repr(job),
            job.model_dump_json(),
            "".join(traceback.format_exception(caught.value)),
            str(validation.value),
            caplog.text,
        ]
    )
    assert USER_PASSWORD not in rendered
    assert converter.model_dump(context={"reveal_secrets": True}) == raw
    assert converter.model_dump(mode="json") == {"password": "**********"}


def test_pdf_password_rejects_null_characters(tmp_path):
    with pytest.raises(WrongPassword):
        convert(SAMPLES / "plain.pdf", "pdf", {"password": "test\0value"}, out_dir=tmp_path)
    assert not list(tmp_path.iterdir())


def test_same_format_plan_keeps_secret_for_an_in_place_run(tmp_path):
    from convertly_core.engine import BatchInput, plan_batch

    src = tmp_path / "in.pdf"
    shutil.copyfile(SAMPLES / "user-password.pdf", src)
    plan = plan_batch(
        [BatchInput(src, None)], "pdf", {"pdf_unlock": {"password": USER_PASSWORD}}, in_place=True
    )
    [item] = plan.items
    assert item.options == {"password": "**********"}
    assert USER_PASSWORD not in repr(plan)
    result = convert(src, "pdf", item.options | item.secrets)
    with Pdf.open(result.output) as pdf:
        assert not pdf.is_encrypted
