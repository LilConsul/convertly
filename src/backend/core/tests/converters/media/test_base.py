"""How every media converter runs ffmpeg: locked down, limited, with progress and clear errors."""

import os
import subprocess
from typing import override

import pytest

from convertly_core.converters.media import base
from convertly_core.converters.media.base import FFMPEG, VIDEO_SOURCES, MediaConverter
from convertly_core.converters.media.probe import MediaInfo
from convertly_core.core_settings import CoreSettings
from convertly_core.errors import (
    ConversionFailedError,
    ConvertlyError,
    InputTooLargeError,
    InvalidInputError,
    MissingToolError,
)
from convertly_core.framework.models import ConverterOutput

pytestmark = pytest.mark.integration


class Encoder(MediaConverter):
    """The smallest converter on the base: to mkv, with `start` and `duration`."""

    name = "encoder"
    sources = VIDEO_SOURCES
    targets = frozenset({"mkv"})

    start: float | None = None
    duration: float | None = None
    codec: str = "mpeg4"

    @override
    def _convert(self, src, source, target, work_dir):
        info = self._probe(src)
        out = work_dir / f"{src.stem}.{target}"
        args = ["-map", "0:V:0", "-c:v", self.codec]
        self._encode(src, out, args, info=info, start=self.start, duration=self.duration)
        return ConverterOutput(files=[out])


@pytest.fixture
def work_dir(tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


@pytest.fixture
def recorded(monkeypatch):
    """Every `run_tool` call: (args as text, keywords). The programs still run."""
    calls = []
    real = base.run_tool

    def record(args, **kwargs):
        calls.append(([os.fspath(a) for a in args], kwargs))
        return real(args, **kwargs)

    monkeypatch.setattr(base, "run_tool", record)
    return calls


def test_command_is_locked_down(make_video, work_dir, recorded, ffmpeg):
    src = make_video()
    Encoder().run(src, "mp4", "mkv", work_dir)
    assert len(recorded) == 2
    for args, _ in recorded:
        assert args[0] == str(ffmpeg)
        at = args.index("-i")
        assert args[at + 1] == f"file:{src.absolute()}"
        before = args[1:at]
        assert before[before.index("-protocol_whitelist") + 1] == "file,pipe"
        assert before[before.index("-f") + 1] == "mov"
        assert "-nostdin" in before


def test_playlist_posing_as_ts_reads_nothing(make_video, tmp_path):
    secret = make_video("secret.ts", seconds=1)
    fake = tmp_path / "fake.ts"
    fake.write_text(f"#EXTM3U\n#EXTINF:1,\n{secret.as_uri()}\n#EXT-X-ENDLIST\n")
    converter = Encoder()
    with pytest.raises(ConvertlyError) as err:
        converter._probe(fake)
    assert "secret" not in str(err.value)


def test_playlist_bytes_behind_ts_packets(make_video, tmp_path, work_dir):
    """The same with sync bytes in front, so the file passes for ts."""
    secret = make_video("secret.ts", seconds=1)
    fake = tmp_path / "fake.ts"
    packets = (b"\x47" + b"\xff" * 187) * 5
    fake.write_bytes(packets + f"\n#EXTM3U\n{secret.as_uri()}\n".encode())
    with pytest.raises(ConvertlyError):
        Encoder().run(fake, "ts", "mkv", work_dir)
    assert list(work_dir.iterdir()) == []


@pytest.mark.parametrize("name", ["-i.mp4", "動画 1.mp4", "a%03d.mp4", "a'b.mp4"])
def test_names(make_video, work_dir, name):
    (out,) = Encoder().run(make_video(name, seconds=1), "mp4", "mkv", work_dir).files
    assert out.name == f"{name.removesuffix('.mp4')}.mkv"
    assert out.stat().st_size > 0


def test_too_long_is_refused_before_encoding(make_video, work_dir, recorded, use_core_settings):
    use_core_settings(CoreSettings(max_media_seconds=3))
    with pytest.raises(InputTooLargeError, match="limit is 3 s"):
        Encoder().run(make_video(), "mp4", "mkv", work_dir)
    assert len(recorded) == 1  # only the probe


def test_a_short_part_of_a_long_file_is_fine(make_video, work_dir, use_core_settings):
    use_core_settings(CoreSettings(max_media_seconds=3))
    (out,) = Encoder(duration=2).run(make_video(), "mp4", "mkv", work_dir).files
    assert out.exists()
    # only the rest counts
    (out,) = Encoder(start=3).run(make_video(), "mp4", "mkv", work_dir).files
    assert out.exists()


def test_unknown_length_stops_at_the_limit(make_video, work_dir, monkeypatch, use_core_settings):
    use_core_settings(CoreSettings(max_media_seconds=3))
    monkeypatch.setattr(
        base, "parse_probe", lambda _: MediaInfo(None, has_video=True, has_audio=True)
    )
    with pytest.raises(InputTooLargeError, match="limit is 3 s"):
        Encoder().run(make_video(), "mp4", "mkv", work_dir)


def test_a_wrong_stated_length_never_cuts_the_output(make_video, work_dir, monkeypatch):
    monkeypatch.setattr(
        base, "parse_probe", lambda _: MediaInfo(1.0, has_video=True, has_audio=True)
    )
    (out,) = Encoder().run(make_video(), "mp4", "mkv", work_dir).files
    monkeypatch.undo()
    length = Encoder()._probe(out).duration
    assert length == pytest.approx(5, abs=0.2)


def test_start_past_the_end(make_video, work_dir):
    with pytest.raises(InvalidInputError, match="start is 60 s, but the file is 5 s long"):
        Encoder(start=60).run(make_video(audio=False), "mp4", "mkv", work_dir)


def test_progress_rises(make_video, work_dir):
    seen = []
    Encoder().run(make_video(), "mp4", "mkv", work_dir, progress=seen.append)
    fractions = [p.fraction for p in seen]
    assert fractions == sorted(fractions)
    assert len(fractions) > 2
    assert fractions[-1] == 1.0


def test_progress_lines_map_into_the_span():
    seen = []
    converter = Encoder()
    converter._progress = seen.append
    on_line = converter._reader("in.mp4", length=10.0, span=(0.4, 1.0))
    for line in ("out_time_us=N/A", "frame=3", "out_time_us=5000000", "out_time_us=4000000"):
        on_line(line)
    assert [p.fraction for p in seen] == [0.7, 0.7]


def test_missing_encoder(make_video, work_dir):
    with pytest.raises(MissingToolError) as err:
        Encoder(codec="libnothing").run(make_video(seconds=1), "mp4", "mkv", work_dir)
    assert "libnothing" in str(err.value)
    assert "CONVERTLY_FFMPEG_PATH" in str(err.value)


def test_errors_hide_paths(make_video, tmp_path, work_dir):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(make_video(seconds=1).read_bytes()[:3000])
    with pytest.raises(InvalidInputError) as err:
        Encoder().run(broken, "mp4", "mkv", work_dir)
    assert str(err.value) == "broken.mp4 is not a readable media file"


def test_encode_errors_are_one_line_without_paths(make_video, work_dir, monkeypatch):
    src = make_video(seconds=1)

    def fail(*_args, **_kwargs):
        raise ConversionFailedError(
            "ffmpeg exited with code 1: [mov @ 0x7f] first\n"
            f"[out#0 @ 000001f0] Cannot write file:{work_dir / 'in.mkv'}: no space\n"
            "Conversion failed!"
        )

    info = Encoder()._probe(src)
    monkeypatch.setattr(base, "run_tool", fail)
    with pytest.raises(ConversionFailedError) as err:
        Encoder()._encode(src, work_dir / "in.mkv", [], info=info)
    assert str(err.value) == "ffmpeg failed on in.mp4: Cannot write in.mkv: no space"


def test_memory_error_is_kept(make_video, work_dir, monkeypatch):
    src = make_video(seconds=1)
    message = "ffmpeg ran out of memory (memory limit 1000 bytes)"

    def fail(*_args, **_kwargs):
        raise ConversionFailedError(message)

    monkeypatch.setattr(base, "run_tool", fail)
    with pytest.raises(ConversionFailedError, match="out of memory"):
        Encoder().run(src, "mp4", "mkv", work_dir)


@pytest.mark.parametrize(
    ("memory", "cores", "threads"), [(None, 16, 16), ("2GB", 16, 4), ("2GB", 2, 2)]
)
def test_threads_and_limits(
    make_video, work_dir, monkeypatch, use_core_settings, memory, cores, threads
):
    use_core_settings(CoreSettings(tool_memory_limit=memory))
    src = make_video(seconds=1)
    monkeypatch.setattr(base.os, "process_cpu_count", lambda: cores)
    calls = []

    def record(args, **kwargs):
        calls.append((list(args), kwargs))
        kwargs["on_line"]("frame=1")
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(base, "run_tool", record)
    info = MediaInfo(1.0, has_video=True, has_audio=True)
    Encoder()._encode(src, work_dir / "in.mkv", [], info=info)
    ((args, kwargs),) = calls
    assert args[args.index("-threads") + 1] == str(threads)
    assert kwargs["timeout"] == 900
    assert kwargs["cpu_seconds"] == 900 * threads


@pytest.mark.parametrize("strip", [True, False])
def test_metadata(make_video, work_dir, recorded, strip):
    src = make_video(seconds=1, args=["-metadata", "title=Holiday"])
    (out,) = Encoder(strip_metadata=strip).run(src, "mp4", "mkv", work_dir).files
    assert (b"Holiday" in out.read_bytes()) is not strip
    args = recorded[-1][0]
    assert args[args.index("-map_metadata") + 1] == ("-1" if strip else "0")


def test_the_requirement():
    assert FFMPEG.managed
    assert FFMPEG.version_args == ("-version",)
    assert len(VIDEO_SOURCES) == 12
    assert MediaConverter.queue == "slow"
