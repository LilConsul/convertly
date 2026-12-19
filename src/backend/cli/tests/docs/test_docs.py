import json

from cli.tests.conftest import run
from convertly_core.framework import registry


def _docs():
    r = run("docs")
    assert r.exit_code == 0, r.output
    return r.stdout


def _section(text, title):
    """The body of the `## title` section."""
    return text.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]


def test_docs_lists_every_registered_conversion():
    conversions = _section(_docs(), "Conversions")
    pairs = [(c.source, c.target) for c in registry.supported()]
    pairs += [(u.source, u.target) for u in registry.unavailable()]
    assert pairs
    for source, target in pairs:
        assert any(
            line.startswith(f"| `{source}` | `{target}` |") for line in conversions.splitlines()
        ), (source, target)


def test_docs_lists_every_option():
    from convertly_core.framework.catalog import catalog

    text = _docs()
    converters = _section(text, "Converters")
    cat = catalog()
    assert cat.converters
    for converter in cat.converters:
        part = converters.split(f"### {converter.label} (`{converter.name}`)", 1)[1]
        part = part.split("\n### ", 1)[0]
        for option in converter.options:
            row = next(
                line for line in part.splitlines() if line.startswith(f"| `{option.name}` |")
            )
            assert f"| {option.type} |" in row
            if option.has_default and option.default is not None:
                assert f"`{json.dumps(option.default)}`" in row
            if option.minimum is not None:
                assert f"{option.minimum:g}" in row
            for choice in option.choices or []:
                assert f"`{choice.value}`" in row
            if option.targets is not None:
                for target in option.targets:
                    assert f"`{target}`" in row


def test_docs_marks_unavailable_with_reason(monkeypatch):
    from convertly_core.framework import catalog as catalog_module

    real = catalog_module.catalog
    reason = "needs the frobnicator"
    monkeypatch.setattr(
        "convertly_cli.docs.command.catalog",
        lambda: real(lambda _cls: reason),
    )
    conversions = _section(_docs(), "Conversions")
    assert reason in conversions


def test_docs_writes_file(tmp_path):
    out = tmp_path / "formats.md"
    r = run("docs", "-o", out)
    assert r.exit_code == 0
    assert r.stdout == ""
    assert out.read_text(encoding="utf-8") == _docs()
    assert out.read_text(encoding="utf-8").startswith("# Convertly formats\n")


def test_docs_refuses_overwrite(tmp_path):
    out = tmp_path / "formats.md"
    out.write_text("keep", encoding="utf-8")
    r = run("docs", "-o", out)
    assert r.exit_code == 3
    assert r.stderr.startswith(f"Error: {out} already exists")
    assert out.read_text(encoding="utf-8") == "keep"
    assert run("docs", "-o", out, "--force").exit_code == 0
    assert out.read_text(encoding="utf-8").startswith("# Convertly formats")


def test_docs_output_is_stable(tmp_path):
    first, second = _docs(), _docs()
    assert first == second
    assert str(tmp_path) not in first
    assert "\r" not in first


def test_docs_unwritable_output_is_a_clean_error(tmp_path):
    out = tmp_path / "missing-folder" / "formats.md"

    r = run("docs", "-o", out)

    assert r.exit_code == 3
    assert r.stderr.startswith(f"Error: cannot write {out}: ")
    assert "Traceback" not in r.output


def test_markdown_without_status_is_the_same_on_every_machine():
    from convertly_cli.docs.render import markdown
    from convertly_core.framework.catalog import catalog

    ready = markdown(catalog(lambda _cls: None), status=False)

    assert "| Source | Target | Converter |\n" in ready
    assert "| `png` | `jpg` | `image` |\n" in ready
    assert "available" not in _section(ready, "Conversions")
