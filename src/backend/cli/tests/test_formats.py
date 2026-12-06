from cli.tests.conftest import run


def test_formats_lists_pairs():
    r = run("formats")
    assert r.exit_code == 0
    assert "png -> jpg" in r.stdout


def test_formats_all():
    assert run("formats", "--all").exit_code == 0


def test_formats_describe():
    r = run("formats", "image")
    assert "--quality" in r.stdout
    assert "--strip-metadata" in r.stdout
    assert "Remove EXIF" in r.stdout


def test_formats_uses_rich_click():
    import rich_click

    from convertly_cli.commands.formats import formats

    assert isinstance(formats, rich_click.RichCommand)
