"""The `audio` converter, with a real ffmpeg on generated samples."""

import re

import pytest

from convertly_core.converters.media.audio import AudioConverter
from convertly_core.converters.media.probe import parse_probe
from convertly_core.converters.media.sound import AUDIO_MAP, SAMPLE_RATES, encode_audio
from convertly_core.errors import InputTooLargeError, InvalidInputError
from convertly_core.formats import detect_format

TARGETS = ["mp3", "wav", "flac", "ogg", "opus", "aac", "m4a", "aiff", "alac"]
WITH_COVER = ["mp3", "flac", "m4a", "alac", "aiff"]


@pytest.fixture
def make_audio(tmp_path, run_ffmpeg):
    """Write a tone; the format comes from the extension."""

    def factory(name="in.wav", *, seconds=1, rate=44100, args=()):
        path = tmp_path / name
        source = f"sine=sample_rate={rate}"
        run_ffmpeg("-f", "lavfi", "-i", source, "-t", str(seconds), *args, f"file:{path}")
        return path

    return factory


@pytest.fixture
def make_song(tmp_path, run_ffmpeg, make_audio, make_image):
    """A tone with a title, an artist and, where the format can, a cover picture."""

    def factory(name="song.flac", *, seconds=2, cover=True):
        path = tmp_path / name
        args = ["-i", make_audio("tone.wav", seconds=seconds)]
        if cover:
            args += ["-i", make_image("cover.png", size=(64, 64)), "-map", "0", "-map", "1"]
            args += ["-c:v", "copy", "-disposition:v", "attached_pic"]
        run_ffmpeg(*args, "-metadata", "title=Blue", "-metadata", "artist=Ann", path)
        return path

    return factory


def _tagged(text):
    return bool(re.search(r"title +: Blue", text) and re.search(r"artist +: Ann", text))


@pytest.mark.integration
@pytest.mark.parametrize("target", TARGETS)
def test_wav_to_every_target(make_audio, convert_to, measure, target):
    out = convert_to(make_audio(), target)
    assert detect_format(out) == target
    assert 0.9 <= measure(out).seconds <= 1.2


# ape is missing: ffmpeg reads it but cannot write a sample.
SOURCES = [
    ("in.mp3", "mp3", ()),
    ("in.flac", "flac", ()),
    ("in.ogg", "ogg", ("-c:a", "libvorbis")),
    ("in.opus", "opus", ()),
    ("in.aac", "aac", ()),
    ("in.m4a", "m4a", ()),
    ("in.m4a", "alac", ("-c:a", "alac")),
    ("late.m4a", "alac", ("-c:a", "alac", "-movflags", "-faststart")),
    ("in.aiff", "aiff", ()),
    ("in.wma", "wma", ()),
    ("in.mka", "mka", ()),
    ("in.ac3", "ac3", ()),
]


@pytest.mark.integration
@pytest.mark.parametrize(("name", "fmt", "args"), SOURCES, ids=str)
def test_every_source(make_audio, convert_to, measure, name, fmt, args):
    src = make_audio(name, args=args)
    assert detect_format(src) == fmt
    assert measure(convert_to(src, "wav")).audio


@pytest.mark.integration
def test_amr(tmp_path, convert_to, measure):
    src = tmp_path / "memo.amr"
    src.write_bytes(b"#!AMR\n" + (b"\x3c" + b"\x00" * 31) * 50)  # 20 ms frames at 12.2 kbit/s
    out = measure(convert_to(src, "mp3"))
    assert 0.9 <= out.seconds <= 1.2


@pytest.mark.integration
def test_alac_is_saved_as_m4a(make_audio, convert_to):
    assert convert_to(make_audio(), "alac").name == "in.m4a"


def test_a_batch_names_alac_m4a(tmp_path):
    from convertly_core.engine.batch import BatchInput, _planned_path

    song = BatchInput(tmp_path / "song.flac", relative=None)
    plain = _planned_path(song, "alac", 1, out_dir=None, name=None)
    named = _planned_path(song, "alac", 1, out_dir=None, name="{n}_{stem}")
    assert (plain.name, named.name) == ("song.m4a", "1_song.m4a")


@pytest.mark.integration
@pytest.mark.parametrize("target", WITH_COVER)
def test_tags_and_cover_are_kept(make_song, convert_to, measure, target):
    out = measure(convert_to(make_song(), target))
    assert _tagged(out.text)
    assert parse_probe(out.text).cover is not None


@pytest.mark.integration
@pytest.mark.parametrize("target", ["ogg", "opus", "aac", "wav"])
def test_tags_are_kept_where_no_cover_fits(make_song, convert_to, measure, target):
    assert _tagged(measure(convert_to(make_song(), target)).text)


@pytest.mark.integration
@pytest.mark.parametrize("source", ["ogg", "opus"])
@pytest.mark.parametrize("target", ["mp3", "m4a", "flac", "opus"])
def test_tags_of_an_ogg(make_song, convert_to, measure, source, target):
    """Ogg keeps its tags on the stream, where ffmpeg would leave them behind."""
    src = make_song(f"song.{source}", cover=False)
    assert _tagged(measure(convert_to(src, target)).text)


@pytest.mark.integration
def test_flac_to_mp3_at_320k_keeps_the_tags(make_song, convert_to, measure):
    out = measure(convert_to(make_song(), "mp3", bitrate="320k"))
    assert "320 kb/s" in out.text
    assert _tagged(out.text)


@pytest.mark.integration
@pytest.mark.parametrize("name", ["song.flac", "song.ogg"])
@pytest.mark.parametrize("target", TARGETS)
def test_strip_metadata(make_song, convert_to, measure, name, target):
    src = make_song(name, cover=name.endswith("flac"))
    out = measure(convert_to(src, target, strip_metadata=True))
    assert "Blue" not in out.text
    assert "Ann" not in out.text
    assert "attached pic" not in out.text


@pytest.mark.integration
def test_trim_keeps_the_cover(make_song, convert_to, measure):
    out = measure(convert_to(make_song(seconds=5), "mp3", start=1, duration=2))
    assert 1.8 <= out.seconds <= 2.2
    assert parse_probe(out.text).cover is not None


@pytest.mark.integration
def test_progress_and_limit_with_a_cover(make_song, tmp_path, use_core_settings):
    """ffmpeg 7 tells no time when it copies a cover along, so that is a run of its own."""
    from convertly_core import convert
    from convertly_core.core_settings import CoreSettings

    song, seen = make_song(seconds=5), []
    convert(song, "mp3", out_dir=tmp_path / "out", progress=lambda p: seen.append(p.fraction))
    assert seen == sorted(seen)

    use_core_settings(CoreSettings(max_media_seconds=2))
    with pytest.raises(InputTooLargeError, match="the limit is 2 s"):
        convert(song, "mp3", out_dir=tmp_path / "out2")


@pytest.mark.integration
def test_start_past_the_end(make_audio, convert_to):
    with pytest.raises(InvalidInputError, match="start is 9 s"):
        convert_to(make_audio(), "mp3", start=9)


@pytest.mark.integration
@pytest.mark.parametrize("target", TARGETS)
def test_sample_rate_and_channels(make_audio, convert_to, measure, target):
    text = measure(convert_to(make_audio(), target, sample_rate=24000, channels=2)).text
    # Opus always plays at 48 kHz, whatever it was made from.
    assert ("48000 Hz" if target == "opus" else "24000 Hz") in text
    assert "stereo" in text


@pytest.mark.integration
@pytest.mark.parametrize("encoder", SAMPLE_RATES)
def test_every_rate_takes_every_bitrate(make_audio, run_ffmpeg, encoder):
    """The encoder gets the nearest bitrate it has; none of the pairs is an error."""
    outputs = [
        arg
        for rate in SAMPLE_RATES[encoder]
        for channels in (1, 2)
        for kbits in (32, 512)
        for arg in (
            *AUDIO_MAP,
            *encode_audio(encoder, kbits, sample_rate=rate, channels=channels),
            *("-f", "null", "-"),
        )
    ]
    run_ffmpeg("-i", make_audio(seconds=0.3), *outputs)


@pytest.mark.integration
@pytest.mark.parametrize("target", TARGETS)
def test_normalize_sets_the_loudness(make_audio, convert_to, ffmpeg, measure, target):
    import subprocess

    quiet = make_audio(seconds=6, rate=96000, args=("-af", "volume=-20dB"))
    out = convert_to(quiet, target, normalize=True)

    command = [ffmpeg, "-nostdin", "-i", out, "-af", "ebur128", "-f", "null", "-"]
    text = subprocess.run(command, capture_output=True, check=True).stderr.decode()
    assert float(re.findall(r"I: +(-[\d.]+) LUFS", text)[-1]) == pytest.approx(-23, abs=1.5)
    assert "192000 Hz" not in measure(out).text  # what the filter puts out


@pytest.mark.integration
@pytest.mark.usefixtures("ffmpeg")
def test_tag_without_sound(tmp_path, convert_to):
    src = tmp_path / "broken.mp3"
    src.write_bytes(b"ID3\x04" + b"\x00" * 64)
    with pytest.raises(InvalidInputError):
        convert_to(src, "wav")


@pytest.mark.parametrize("target", ["wav", "flac", "alac", "aiff"])
def test_bitrate_is_rejected_for_lossless(option_errors, target):
    (message,) = option_errors(AudioConverter, target, {"bitrate": "192k"})
    assert "bitrate only applies to aac, m4a, mp3, ogg, opus output" in message


def test_rate_the_format_does_not_have(option_errors):
    (message,) = option_errors(AudioConverter, "opus", {"sample_rate": 44100})
    assert "opus has no sample rate 44100; it has 8000, 12000, 16000, 24000, 48000" in message


def test_lossless_formats_take_any_rate():
    made = AudioConverter.model_validate({"sample_rate": 192000}, context={"target": "flac"})
    assert made.sample_rate == 192000


@pytest.mark.parametrize("channels", [0, 3])
def test_one_or_two_channels(option_errors, channels):
    assert option_errors(AudioConverter, "mp3", {"channels": channels})


def test_options_as_typed_in_the_cli():
    typed = {"sample-rate": "44100", "channels": "1", "bitrate": "320k", "normalize": "true"}
    made = AudioConverter.model_validate_strings(typed, context={"target": "mp3"})
    assert (made.sample_rate, made.channels, made.bitrate, made.normalize) == (44100, 1, 320, True)
