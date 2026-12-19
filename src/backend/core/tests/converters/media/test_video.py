"""The `video` and `animation` converters, with a real ffmpeg on generated samples."""

import pytest
from PIL import Image

from convertly_core.converters.media.base import VIDEO_SOURCES
from convertly_core.converters.media.video import VideoConverter
from convertly_core.core_settings import CoreSettings
from convertly_core.errors import InvalidInputError
from convertly_core.formats import detect_format

pytestmark = pytest.mark.integration

# What ffmpeg needs to write a sample whose defaults do not fit the container.
SAMPLE_ARGS = {
    "3gp": ["-c:v", "libx264", "-c:a", "aac", "-f", "3gp"],
    "ogv": ["-c:v", "libtheora", "-c:a", "libvorbis"],
    "webm": ["-deadline", "realtime", "-cpu-used", "8"],
    "m4v": ["-f", "ipod", "-brand", "M4V "],
    "mpeg": ["-f", "vob"],
}


@pytest.mark.parametrize("target", ["mp4", "webm", "mkv", "mov", "avi", "gif", "webp"])
def test_video_targets(make_video, convert_to, target):
    out = convert_to(make_video(seconds=1), target)
    assert detect_format(out) == target


@pytest.mark.parametrize("target", ["mp4", "webm", "mkv", "mov", "avi"])
def test_gif_to_video(make_video, convert_to, measure, target):
    gif = make_video("in.gif", seconds=1, audio=False)
    out = convert_to(gif, target)
    assert detect_format(out) == target
    assert measure(out).seconds == pytest.approx(1, abs=0.15)


@pytest.mark.parametrize("source", sorted(VIDEO_SOURCES))
def test_every_source_converts(make_video, convert_to, measure, source):
    src = make_video(f"in.{source}", seconds=1, args=SAMPLE_ARGS.get(source, []))
    assert detect_format(src) == source
    out = measure(convert_to(src, "mp4"))
    assert out.audio
    assert out.size == (320, 240)


def test_trim(make_video, convert_to, measure):
    out = measure(convert_to(make_video(), "mp4", start=2, duration=3))
    assert 2.8 <= out.seconds <= 3.2


def test_trimmed_gif(make_video, convert_to):
    with Image.open(convert_to(make_video(), "gif", start="0:04", duration=0.5)) as im:
        assert getattr(im, "n_frames", 1) == pytest.approx(6, abs=1)  # 12 fps


@pytest.fixture
def short_picture(run_ffmpeg, tmp_path):
    """A file of 6 s whose picture ends after 2 s."""
    path = tmp_path / "short.mp4"
    run_ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=size=64x64:rate=10:duration=2"),
        *("-f", "lavfi", "-i", "sine=duration=6", path),
    )
    return path


@pytest.mark.parametrize("target", ["mp4", "webm", "gif", "webp"])
def test_start_after_the_picture_ended(short_picture, convert_to, target):
    with pytest.raises(InvalidInputError, match=r"short\.mp4 has no picture from 4 s on"):
        convert_to(short_picture, target, start=4)


@pytest.mark.parametrize(
    ("target", "what"), [("mp4", "picture"), ("gif", "picture"), ("mp3", "sound")]
)
def test_start_past_an_unknown_end(make_video, run_ffmpeg, convert_to, tmp_path, target, what):
    """Browsers record webm files that do not say how long they are."""
    live = tmp_path / "live.webm"
    source = make_video("in.webm", seconds=2, size="64x64")
    run_ffmpeg("-i", source, "-c", "copy", "-live", "1", "-f", "webm", live)
    with pytest.raises(InvalidInputError, match=f"has no {what} from 60 s on"):
        convert_to(live, target, start=60)


def test_resize_never_upscales(make_video, convert_to, measure):
    assert measure(convert_to(make_video(seconds=1), "mp4", resize="640x640")).size == (320, 240)


@pytest.mark.parametrize("resize", [None, "101x101"])
def test_odd_sizes(make_video, convert_to, measure, resize):
    args = ["-c:v", "ffv1"]  # takes odd sizes, unlike H.264
    src = make_video("in.mkv", seconds=1, size="323x243", args=args)
    options = {} if resize is None else {"resize": resize}
    size = measure(convert_to(src, "mp4", **options)).size
    assert size[0] % 2 == size[1] % 2 == 0
    assert max(size) <= (322 if resize is None else 101)


def test_rotated_phone_video(make_video, run_ffmpeg, convert_to, measure, tmp_path):
    src = tmp_path / "phone.mp4"
    plain = make_video("plain.mp4", seconds=1)
    run_ffmpeg("-display_rotation", "90", "-i", plain, "-c", "copy", src)
    assert "rotation of" in measure(src).text
    assert measure(convert_to(src, "mp4")).size == (240, 320)


def test_mute(make_video, convert_to, measure):
    assert not measure(convert_to(make_video(seconds=1), "mp4", mute=True)).audio


def test_video_without_sound(make_video, convert_to, measure):
    assert not measure(convert_to(make_video(seconds=1, audio=False), "mp4")).audio


def test_audio_only_file(run_ffmpeg, convert_to, tmp_path):
    src = tmp_path / "song.wmv"
    run_ffmpeg("-f", "lavfi", "-i", "sine", "-t", "1", "-f", "asf", src)
    with pytest.raises(InvalidInputError, match=r"song\.wmv has no video"):
        convert_to(src, "mp4")


def test_gif_defaults(make_video, convert_to):
    src = make_video(seconds=1, size="1280x720", args=["-r", "30"])
    with Image.open(convert_to(src, "gif")) as im:
        assert im.width == 480
        assert getattr(im, "n_frames", 1) == 12
        assert im.info["loop"] == 0


def test_webp_defaults(make_video, convert_to):
    with Image.open(convert_to(make_video(seconds=1, size="1280x720"), "webp")) as im:
        assert im.width == 640
        assert getattr(im, "n_frames", 1) == 15
        assert im.info["loop"] == 0


def test_resize_replaces_the_cap(make_video, convert_to):
    src = make_video(seconds=1, size="1280x720")
    with Image.open(convert_to(src, "gif", resize="800x800", fps=5)) as im:
        assert im.width == 800
        assert getattr(im, "n_frames", 1) == 5


def test_wide_pixels_become_square_in_a_gif(make_video, convert_to):
    src = make_video(seconds=1, args=["-vf", "setsar=2/1"])  # shown as 640x240
    with Image.open(convert_to(src, "gif")) as im:
        assert im.size == (480, 180)


def test_fps(make_video, convert_to, measure):
    assert measure(convert_to(make_video(seconds=1), "mp4", fps=10)).fps == 10


def test_crf_and_preset(make_video, convert_to):
    src = make_video(seconds=1)
    good = convert_to(src, "mp4", crf=18, preset="slow").stat().st_size
    small = convert_to(src, "webm", crf=50, preset="fast").stat().st_size
    assert small < good


def test_gps_is_removed(make_video, convert_to, measure):
    src = make_video(seconds=1, args=["-metadata", "location=+52.5200+013.4050/"])
    assert "+52.5200" in measure(src).text
    kept = measure(convert_to(src, "mov", strip_metadata=False)).text
    assert "+52.5200" in kept
    assert "+52.5200" not in measure(convert_to(src, "mp4")).text


def test_crf_is_rejected_for_avi(option_errors):
    messages = option_errors(VideoConverter, "avi", {"crf": 20})
    assert messages == ["Value error, crf only applies to mkv, mov, mp4, webm output"]


@pytest.mark.parametrize("option", [{"mute": True}, {"audio_bitrate": "128k"}, {"preset": "slow"}])
def test_options_a_gif_has_no_use_for(option_errors, option):
    (message,) = option_errors(VideoConverter, "gif", option)
    assert "only applies to" in message


def test_pixel_format(make_video, convert_to, measure):
    src = make_video(seconds=1, args=["-c:v", "libx264", "-pix_fmt", "yuv444p"])
    assert "yuv444p" in measure(src).text
    assert "yuv420p" in measure(convert_to(src, "mp4")).text


@pytest.mark.parametrize("target", ["mp4", "webm", "avi"])
def test_surround_sound(run_ffmpeg, convert_to, measure, tmp_path, target):
    src = tmp_path / "film.mkv"
    sound = "anullsrc=channel_layout=5.1(side):sample_rate=48000"
    picture = "testsrc2=size=320x240:rate=25"
    inputs = ["-f", "lavfi", "-i", picture, "-f", "lavfi", "-i", sound]
    run_ffmpeg(*inputs, "-t", "1", "-c:a", "ac3", src)
    assert "5.1(side)" in measure(src).text
    assert measure(convert_to(src, target)).audio


@pytest.mark.parametrize(
    ("memory", "preset", "lookahead"),
    [
        ("3GB", "medium", True),
        ("3GB", "slow", True),
        ("3GB", "fast", False),
        (None, "medium", False),
    ],
)
def test_x264_holds_fewer_frames_under_a_memory_limit(use_core_settings, memory, preset, lookahead):
    """At 4K the frames it looks ahead at take most of the memory."""
    use_core_settings(CoreSettings(tool_memory_limit=memory))
    args = VideoConverter(preset=preset)._video_args("mp4")
    assert ("-rc-lookahead" in args) is lookahead
