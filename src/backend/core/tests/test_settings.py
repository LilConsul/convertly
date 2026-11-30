import tempfile
from pathlib import Path

from convertly_core.settings import CoreSettings, get_settings


def test_defaults():
    s = get_settings()
    assert s.max_input_size == 200_000_000
    assert s.max_image_pixels == 100_000_000
    assert s.max_pdf_pages == 500
    assert s.tool_timeout_seconds == 300
    assert s.default_min_ssim == 0.97
    assert (s.ffmpeg_path, s.pandoc_path, s.soffice_path) == ("ffmpeg", "pandoc", "soffice")
    assert s.temp_dir == Path(tempfile.gettempdir())


def test_get_settings_is_cached():
    assert get_settings() is get_settings()


def test_toml_file_in_cwd(tmp_path):
    (tmp_path / "convertly.toml").write_text("max_pdf_pages = 7\n")
    assert CoreSettings().max_pdf_pages == 7


def test_env_beats_toml(tmp_path, monkeypatch):
    (tmp_path / "convertly.toml").write_text("max_pdf_pages = 7\n")
    monkeypatch.setenv("CONVERTLY_MAX_PDF_PAGES", "9")
    assert CoreSettings().max_pdf_pages == 9


def test_init_beats_env(monkeypatch):
    monkeypatch.setenv("CONVERTLY_MAX_PDF_PAGES", "9")
    assert CoreSettings(max_pdf_pages=3).max_pdf_pages == 3


def test_env_parses_byte_size(monkeypatch):
    monkeypatch.setenv("CONVERTLY_MAX_INPUT_SIZE", "1KB")
    assert CoreSettings().max_input_size == 1000
