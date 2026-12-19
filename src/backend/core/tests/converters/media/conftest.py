"""Samples and measuring for the converters that run ffmpeg."""

import re
import subprocess
from dataclasses import dataclass

import pytest

from convertly_core.converters.media.probe import parse_probe


@dataclass(frozen=True)
class Measured:
    """What ffmpeg says about a file; `size` is as displayed, after rotation."""

    text: str
    seconds: float | None
    audio: bool
    size: tuple[int, int] | None
    fps: float | None


@pytest.fixture
def measure(ffmpeg):
    def read(path):
        done = subprocess.run([ffmpeg, "-nostdin", "-i", path], capture_output=True, check=False)
        text = done.stderr.decode(errors="replace")
        info = parse_probe(text)
        size = re.search(r"Video: .*?, (\d+)x(\d+)", text)
        fps = re.search(r"([\d.]+) fps", text)
        return Measured(
            text=text,
            seconds=info.duration,
            audio=info.has_audio,
            size=None if size is None else (int(size[1]), int(size[2])),
            fps=None if fps is None else float(fps[1]),
        )

    return read


@pytest.fixture
def option_errors():
    """The messages of the options `converter` refuses for `target`."""
    from pydantic import ValidationError

    def collect(converter, target, options):
        with pytest.raises(ValidationError) as err:
            converter.model_validate(options, context={"target": target})
        return [e["msg"] for e in err.value.errors()]

    return collect


@pytest.fixture
def convert_to(tmp_path):
    """Convert a file through the engine; returns the output path."""
    from convertly_core import convert

    def run(src, target, **options):
        out_dir = tmp_path / "out"
        out_dir.mkdir(exist_ok=True)
        return convert(src, target, options=options, out_dir=out_dir).output

    return run
