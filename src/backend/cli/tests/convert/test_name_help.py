"""`--name` explains itself when it is used wrongly."""

import pytest

from cli.tests.conftest import run_main


@pytest.mark.parametrize("command", ["convert", "clip"])
def test_name_without_a_value_explains_it(command):
    r = run_main(command, "--name")
    assert r.exit_code == 2
    assert "requires an argument" in r.stderr
    assert "--name photo-small" in r.stderr
    assert "{stem} " in r.stderr


def test_another_option_without_a_value_does_not():
    assert "{stem}" not in run_main("convert", "-o").stderr


@pytest.mark.parametrize("template", ["{bogus}", "{stem", "a/b", ""])
def test_a_bad_template_explains_it(png, template):
    r = run_main(png, "-t", "jpg", "--name", template)
    assert r.exit_code == 2
    assert '--name "{stem}-small"' in r.stderr
