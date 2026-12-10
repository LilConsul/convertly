"""The package's public names load on first use, so `convertly_core.formats` stays light."""

import subprocess
import sys

import pytest

import convertly_core

HEAVY = {"pydantic", "click", "rich", "PIL", "pydantic_core"}


def test_formats_import_is_standard_library_only():
    code = (
        "import sys, convertly_core.formats; "
        f"print(sorted({{m.split('.')[0] for m in sys.modules}} & set({sorted(HEAVY)!r})))"
    )
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert run.stdout.strip() == "[]"


def test_formats_import_loads_no_engine():
    code = (
        "import sys, convertly_core.formats; "
        "print([m for m in sys.modules if m.startswith(('convertly_core.engine', "
        "'convertly_core.framework'))])"
    )
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert run.stdout.strip() == "[]"


@pytest.mark.parametrize("name", convertly_core.__all__)
def test_every_public_name_resolves(name):
    assert getattr(convertly_core, name) is not None


def test_from_import_still_works():
    from convertly_core import Converter, convert, register

    assert callable(convert)
    assert callable(register)
    assert isinstance(Converter, type)


def test_unknown_name_raises_attribute_error():
    with pytest.raises(AttributeError, match="no_such_name"):
        _ = convertly_core.no_such_name
