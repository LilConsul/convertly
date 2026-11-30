import sys

from convertly_core.framework import requirements as r


def test_program_found(monkeypatch):
    monkeypatch.setenv("CONVERTLY_FFMPEG_PATH", sys.executable)
    assert r.Program("ffmpeg_path").missing_reason() is None


def test_program_missing(monkeypatch):
    monkeypatch.setenv("CONVERTLY_FFMPEG_PATH", "no-such-program-xyz")
    assert r.Program("ffmpeg_path").missing_reason() == (
        "no-such-program-xyz not found (set CONVERTLY_FFMPEG_PATH)"
    )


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
        def missing_reason(self):
            calls.append(1)
            return None

    req = Counting()
    r.check(req)
    r.check(req)
    assert len(calls) == 1
    r.clear_cache()
    r.check(req)
    assert len(calls) == 2
