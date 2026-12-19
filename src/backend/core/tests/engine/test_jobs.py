import pytest
from pydantic import MISSING, SecretStr, ValidationError

from convertly_core import errors, validate_conversion
from convertly_core.engine.jobs import JOB_SCHEMA_VERSION, Job, run_job
from convertly_core.framework import registry
from convertly_core.framework.models import ConverterOutput
from convertly_core.framework.progress import Progress

pytestmark = pytest.mark.usefixtures("isolated_registry")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def src(tmp_path):
    p = tmp_path / "in" / "photo.png"
    p.parent.mkdir()
    p.write_bytes(PNG)
    return p


def job_for(src, tmp_path, **kw):
    return Job(conversion_id="c1", source=src, target="jpg", out_dir=tmp_path / "out", **kw)


def echo_options(self, _src, target, work_dir):
    out = work_dir / f"x.{target}"
    options = self.model_dump()
    options["password"] = (
        self.password.get_secret_value() if isinstance(self.password, SecretStr) else None
    )
    out.write_text(repr(sorted(options.items())))
    return ConverterOutput(files=[out])


@pytest.fixture
def echo(make_converter):
    fields = {
        "level": (int, 1),
        "password": (SecretStr | MISSING, MISSING),
        "access_token": (SecretStr | MISSING, MISSING),
    }
    registry.register(make_converter("echo", {"png"}, {"jpg"}, body=echo_options, fields=fields))


def test_defaults(src, tmp_path):
    job = job_for(src, tmp_path)
    assert job.schema_version == JOB_SCHEMA_VERSION == 2
    assert job.options == {}
    assert job.request_id is None
    assert job.source_format is None


def test_round_trips_through_json(src, tmp_path):
    job = job_for(src, tmp_path, options={"level": 3, "resize": [10, 20]}, request_id="r-1")
    assert Job.model_validate_json(job.model_dump_json()) == job


def test_unknown_schema_version_rejected(src, tmp_path):
    data = job_for(src, tmp_path).model_dump(mode="json") | {"schema_version": 3}
    with pytest.raises(ValidationError, match="schema_version"):
        Job.model_validate(data)


def test_unknown_field_rejected(src, tmp_path):
    data = job_for(src, tmp_path).model_dump(mode="json") | {"password": "x"}
    with pytest.raises(ValidationError):
        Job.model_validate(data)


def test_job_is_immutable(src, tmp_path):
    job = job_for(src, tmp_path)
    with pytest.raises(ValidationError):
        job.target = "png"


def test_run_job_converts_into_out_dir(src, tmp_path, echo):  # noqa: ARG001
    result = run_job(job_for(src, tmp_path, options={"level": 2}))
    assert result.output == tmp_path / "out" / "photo.jpg"
    assert "('level', 2)" in result.output.read_text()


def test_run_job_overwrites_output_of_an_earlier_attempt(src, tmp_path, echo):  # noqa: ARG001
    job = job_for(src, tmp_path)
    run_job(job)
    assert run_job(job).output.is_file()


def test_secrets_are_merged_at_run_time_only(src, tmp_path, echo):  # noqa: ARG001
    job = job_for(src, tmp_path)
    result = run_job(job, secrets={"password": "hunter2"})
    assert "('password', 'hunter2')" in result.output.read_text()
    assert "hunter2" not in job.model_dump_json()


@pytest.mark.parametrize("name", ["password", "access_token", "access-token"])
def test_checked_options_omit_secrets_by_type(echo, name):  # noqa: ARG001
    checked = validate_conversion("png", "jpg", {"level": 2, name: "test-job-secret"})
    assert checked.options == {"level": 2}
    assert checked.secrets[name.replace("-", "_")].get_secret_value() == "test-job-secret"


def test_run_job_reports_progress(src, tmp_path, echo):  # noqa: ARG001
    seen = []
    run_job(job_for(src, tmp_path), progress=seen.append)
    assert seen == [Progress(0.0, "start"), Progress(1.0, "done")]


def test_run_job_raises_core_errors(src, tmp_path, echo):  # noqa: ARG001
    with pytest.raises(errors.InvalidOptionsError):
        run_job(job_for(src, tmp_path, options={"level": "lots"}))


def test_convert_task_name_is_shared():
    from convertly_core.engine.jobs import CONVERT_TASK

    assert CONVERT_TASK == "convertly.convert"


def test_job_attempt_defaults_to_one(src, tmp_path):
    assert job_for(src, tmp_path).attempt == 1
    with pytest.raises(ValidationError):
        job_for(src, tmp_path, attempt=0)


def test_a_version_1_message_still_runs(src, tmp_path):
    data = job_for(src, tmp_path).model_dump(mode="json") | {"schema_version": 1}
    data.pop("source_format")
    assert Job.model_validate(data).source_format is None


@pytest.fixture
def blob(tmp_path):
    """A text file stored like a blob: named by its hash, no extension."""
    p = tmp_path / "blobs" / "66a045b4"
    p.parent.mkdir()
    p.write_text("Hello\n", encoding="utf-8")
    return p


@pytest.fixture
def txt_to_md(isolated_registry, make_converter):  # noqa: ARG001 - registers into it
    def body(_self, src, target, work_dir):
        out = work_dir / f"out.{target}"
        out.write_text(src.read_text(encoding="utf-8").upper(), encoding="utf-8")
        return ConverterOutput(files=[out])

    registry.register(make_converter("shout", {"txt"}, {"md"}, body=body))


@pytest.mark.usefixtures("txt_to_md")
def test_run_job_uses_the_known_source_format_of_a_file_without_extension(blob, tmp_path):
    job = Job(
        conversion_id="c1", source=blob, target="md", out_dir=tmp_path / "out", source_format="txt"
    )
    result = run_job(job)
    assert result.source_format == "txt"
    assert result.output.read_text(encoding="utf-8") == "HELLO\n"


@pytest.mark.usefixtures("txt_to_md")
def test_without_a_known_format_a_text_blob_cannot_be_detected(blob, tmp_path):
    job = Job(conversion_id="c1", source=blob, target="md", out_dir=tmp_path / "out")
    with pytest.raises(errors.InvalidInputError):
        run_job(job)


def test_unpack_job_rejects_unknown_fields():
    from convertly_core.engine.jobs import UNPACK_TASK, UnpackJob

    assert UNPACK_TASK == "convertly.unpack"
    assert UnpackJob.model_validate({"batch_id": "b"}).schema_version == 1
    with pytest.raises(ValidationError):
        UnpackJob.model_validate({"batch_id": "b", "x": 1})
    with pytest.raises(ValidationError):
        UnpackJob.model_validate({"batch_id": ""})
