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
