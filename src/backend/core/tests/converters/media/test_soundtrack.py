"""The `soundtrack` converter, with a real ffmpeg on generated samples."""

import pytest

from convertly_core.converters.media.soundtrack import SoundtrackConverter
from convertly_core.errors import InvalidInputError
from convertly_core.formats import detect_format

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("target", ["mp3", "m4a", "ogg", "opus", "wav", "flac"])
def test_soundtrack_targets(make_video, convert_to, measure, target):
    out = convert_to(make_video(seconds=1), target)
    assert detect_format(out) == target
    assert measure(out).size is None


def test_trim(make_video, convert_to, measure):
    out = measure(convert_to(make_video(), "mp3", start=2, duration=3))
    assert 2.8 <= out.seconds <= 3.2


def test_video_without_sound(make_video, convert_to):
    with pytest.raises(InvalidInputError, match=r"in\.mp4 has no sound"):
        convert_to(make_video(seconds=1, audio=False), "mp3")


# Layout, sample rate and codec: a plain recording, an old phone, a film, and many channels.
SOUNDS = [
    ("mono", 44100, "aac"),
    ("stereo", 48000, "aac"),
    ("mono", 8000, "pcm_s16le"),
    ("stereo", 96000, "flac"),
    ("5.1(side)", 48000, "ac3"),
    ("7.1", 48000, "flac"),
]


@pytest.mark.parametrize("sound", SOUNDS, ids=lambda s: f"{s[0]}-{s[1]}")
@pytest.mark.parametrize("bitrate", [None, "32k", "512k"])
def test_every_sound_at_every_bitrate(run_ffmpeg, convert_to, tmp_path, sound, bitrate):
    """An encoder takes the nearest rate it has; a lowest or highest value is no error."""
    layout, rate, codec = sound
    src = tmp_path / "film.mkv"
    source = f"aevalsrc=0.1*sin(440*t):channel_layout={layout}:sample_rate={rate}"
    if layout != "mono":
        source = f"sine=sample_rate={rate},aformat=channel_layouts={layout}"
    inputs = ["-f", "lavfi", "-i", "testsrc2=size=64x64:rate=25", "-f", "lavfi", "-i", source]
    run_ffmpeg(*inputs, "-t", "0.5", "-c:a", codec, src)
    options = {} if bitrate is None else {"audio_bitrate": bitrate}
    for target in ("mp3", "m4a", "ogg", "opus", "webm", "mp4", "avi"):
        assert convert_to(src, target, **options).stat().st_size > 0


def test_bitrate_changes_the_size(make_video, convert_to):
    src = make_video()
    low = convert_to(src, "mp3", audio_bitrate=64).stat().st_size

    assert 35_000 < low < 48_000  # 64 kbit/s for 5 s


def test_audio_bitrate_is_rejected_for_flac(option_errors):
    (message,) = option_errors(SoundtrackConverter, "flac", {"audio_bitrate": "192k"})
    assert "audio_bitrate only applies to m4a, mp3, ogg, opus output" in message
