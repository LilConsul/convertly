from typing import override

from convertly_core.framework import requirements as r


def test_module_present():
    assert r.Module("json", extra="x").missing_reason() is None


def test_module_missing_uses_package_name():
    req = r.Module("no_such_mod_xyz", extra="image", package="Pillow")
    assert req.missing_reason() == "Pillow not installed (install convertly-core[image])"


def test_dotted_module_missing_does_not_raise():
    assert r.Module("no_such_pkg_xyz.sub", extra="x").missing_reason() is not None


def test_check_is_cached():
    calls = []

    class Counting(r.Requirement):
        @override
        def missing_reason(self):
            calls.append(1)
            return

    req = Counting()
    r.check(req)
    r.check(req)
    assert len(calls) == 1
    r.clear_cache()
    r.check(req)
    assert len(calls) == 2
