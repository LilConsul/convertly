import pytest

from convertly_core.framework import registry


@pytest.fixture(autouse=True)
def _document_converter(monkeypatch, make_converter):
    """A converter png cannot reach (md, json -> html, pdf), so a filtered list differs from the full one."""
    registry.classes()  # load the real converters first, so _load() won't refill the copies
    monkeypatch.setattr(registry, "_by_name", dict(registry._by_name))
    monkeypatch.setattr(registry, "_by_pair", dict(registry._by_pair))
    registry.register(make_converter("fakedoc", {"md", "json"}, {"html", "pdf"}))


def env_for(shell, line):
    """The environment each shell's script sets for `line` (the command line up to the cursor)."""
    from click.shell_completion import split_arg_string

    if shell == "powershell":
        return {"COMP_WORDS": line}
    words = split_arg_string(line)
    ends_word = line[-1:].isspace() or not words
    if shell == "fish":
        return {"COMP_WORDS": line, "COMP_CWORD": "" if ends_word else words[-1]}
    return {"COMP_WORDS": line, "COMP_CWORD": str(len(words) if ends_word else len(words) - 1)}


def with_env(env, fn):
    """Run `fn` with `env` set in `os.environ`, then restore it."""
    import os

    saved = {key: os.environ.get(key) for key in env}
    os.environ.update(env)
    try:
        return fn()
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@pytest.fixture(autouse=True)
def _cache_dir(tmp_path, monkeypatch):
    """Every completion test gets its own cache folder, never the real user cache."""
    monkeypatch.setenv("CONVERTLY_CACHE_DIR", str(tmp_path / "cache"))
    return tmp_path / "cache"
