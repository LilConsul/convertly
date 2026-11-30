import pytest
from pydantic import SecretStr, ValidationError

from convertly_core.framework import registry
from convertly_core.models import jobs
from convertly_core.options.types import Password

pytestmark = pytest.mark.usefixtures("isolated_registry")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def setup(tmp_path, make_converter):
    registry.register(
        make_converter("locked", {"png"}, {"jpg"}, fields={"password": (Password | None, None)})
    )
    src = tmp_path / "in.png"
    src.write_bytes(PNG)
    return src


def job(src_path, /, **kw):
    data = {
        "src": src_path,
        "target": "jpg",
        "converter": {"converter": "locked", "password": "hunter2"},
    } | kw
    return jobs.job_model().model_validate(data)


def test_validates_into_subclass(setup):
    j = job(setup)
    assert type(j.converter).name == "locked"
    assert j.converter.password == SecretStr("hunter2")
    assert j.id.version == 7


def test_dump_hides_secret(setup):
    text = job(setup).model_dump_json()
    assert "hunter2" not in text and "**********" in text


def test_round_trip_with_reveal(setup):
    j = job(setup)
    dumped = j.model_dump_json(context={"reveal_secrets": True})
    again = jobs.job_model().model_validate_json(dumped)
    assert again.converter.password.get_secret_value() == "hunter2"
    assert again.id == j.id


def test_target_alias(setup):
    assert job(setup, target="JPEG").target == "jpg"


@pytest.mark.parametrize(
    "override",
    [
        {"converter": {"converter": "nope"}},
        {"target": "gif"},
        {"src": "missing.png"},
    ],
)
def test_rejects(setup, override):
    with pytest.raises(ValidationError):
        job(setup, **override)


def test_module_getattr(setup):
    from convertly_core.models.jobs import Job

    assert Job is jobs.job_model()


def test_job_validates_options_against_its_target(tmp_path, make_converter):
    from pydantic import ValidationInfo, field_validator

    base = make_converter("ctx", {"png"}, {"jpg", "gif"}, fields={"quality": (int | None, None)})

    class Ctx(base):
        @field_validator("quality")
        @classmethod
        def _jpg_only(cls, v, info: ValidationInfo):
            if v is not None and info.context and info.context["target"] != "jpg":
                raise ValueError("quality only applies to jpg output")
            return v

    registry.register(Ctx)
    src = tmp_path / "in.png"
    src.write_bytes(PNG)
    model = jobs.job_model()
    ok = {"src": src, "target": "jpg", "converter": {"converter": "ctx", "quality": 50}}
    assert model.model_validate(ok).converter.quality == 50
    with pytest.raises(ValidationError, match="only applies to jpg"):
        model.model_validate(ok | {"target": "gif"})
