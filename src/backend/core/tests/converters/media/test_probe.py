"""Reading what `ffmpeg -i` prints; the texts are saved output, so no ffmpeg is needed."""

from convertly_core.converters.media.probe import MediaInfo, parse_probe

MP4 = """\
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'file:a.mp4':
  Metadata:
    major_brand     : isom
    encoder         : Lavf63.1.102
  Duration: 00:00:05.02, start: 0.000000, bitrate: 357 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 320x240, 25 fps (default)
    Metadata:
      handler_name    : VideoHandler
  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 44100 Hz, mono, fltp, 69 kb/s (default)
At least one output file must be specified
"""

LIVE_WEBM = """\
Input #0, matroska,webm, from 'file:l.webm':
  Duration: N/A, start: 0.000000, bitrate: N/A
  Stream #0:0: Video: vp9 (Profile 0), yuv420p(tv, progressive), 320x240, 25 fps, 25 tbr, 1k tbn
"""

MP3_WITH_COVER = """\
Input #0, mp3, from 'file:m.mp3':
  Duration: 00:00:02.00, start: 0.025056, bitrate: 75 kb/s
  Stream #0:0: Audio: mp3 (mp3float), 44100 Hz, mono, fltp, 64 kb/s, start 0.025057
  Stream #0:1: Video: png, rgb24(pc, gbr/unknown/unknown), 64x64, 90k tbr, 90k tbn (attached pic)
"""

TITLE_LIKE_A_STREAM = """\
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'file:a.mp4':
  Metadata:
    title           : Stream #0:1: Audio: aac
                    : Stream #0:2: Audio: aac
                    : Duration: 99:00:00.00
  Duration: 01:02:03.50, start: 0.000000, bitrate: 357 kb/s
  Stream #0:0[0x1](und): Video: h264 (High), yuv420p, 320x240, 25 fps (default)
"""


def test_video_with_sound():
    assert parse_probe(MP4) == MediaInfo(
        duration=5.02, has_video=True, has_audio=True, sample_rate=44100
    )


def test_unknown_duration():
    info = parse_probe(LIVE_WEBM)
    assert info.duration is None
    assert info.has_video


def test_cover_art_is_not_video():
    assert parse_probe(MP3_WITH_COVER) == MediaInfo(
        duration=2.0, has_video=False, has_audio=True, sample_rate=44100, cover=1
    )


def test_cover_in_a_rare_format_is_left_out():
    assert parse_probe(MP3_WITH_COVER.replace("Video: png", "Video: webp")).cover is None


def test_title_that_looks_like_a_stream():
    info = parse_probe(TITLE_LIKE_A_STREAM)
    assert info == MediaInfo(duration=3723.5, has_video=True, has_audio=False)


def test_nothing_readable():
    assert parse_probe("Invalid data") == MediaInfo(None, has_video=False, has_audio=False)
