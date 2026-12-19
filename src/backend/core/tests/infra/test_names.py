import pytest

from convertly_core.infra.names import sanitize_entry_path, sanitize_filename


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("cat.png", "cat.png"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\photo.jpg", "photo.jpg"),
        ("bad\x00na\x1fme.png", "badname.png"),
        ('a<b>c:d"e|f?g*.png', "a_b_c_d_e_f_g_.png"),
        ("CON.txt", "_CON.txt"),
        ("lpt1", "_lpt1"),
        ("...hidden", "hidden"),
        ("  spaced  ", "spaced"),
        ("", "file"),
        ("../", "file"),
        ("x" * 300 + ".png", "x" * 251 + ".png"),
    ],
)
def test_sanitize_filename(raw, clean):
    assert sanitize_filename(raw) == clean


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("photos/a.png", "photos/a.png"),
        ("photos/2024/a.png", "photos/2024/a.png"),
        ("a\x01b/c:d.png", "ab/c_d.png"),
        ("con.png", "_con.png"),
        ("dir/CON.txt", "dir/_CON.txt"),
        ("a<b>/c?.png", "a_b_/c_.png"),
        ("...", "file"),
        ("", "file"),
    ],
)
def test_sanitize_entry_path(raw, clean):
    assert sanitize_entry_path(raw) == clean


def test_sanitize_entry_path_caps_a_long_path_at_the_file_name():
    assert sanitize_entry_path("d" * 200 + "/" + "x" * 100 + ".png") == "x" * 100 + ".png"
    assert len(sanitize_entry_path("d/" + "x" * 300 + ".png")) == 255
