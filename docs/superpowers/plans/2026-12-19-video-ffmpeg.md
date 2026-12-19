# Video with ffmpeg Implementation Plan

| Status | Created | Updated | Owner |
|:--|:--|:--|:--|
| Draft | 2026-12-19 | 2026-12-19 | [Denys Shevchenko](https://github.com/LilConsul) |

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert video, GIF and soundtracks with ffmpeg on Windows, macOS, Linux and in the worker, with ffmpeg downloaded on demand by the CLI.

**Architecture:** Core learns where ffmpeg is (setting, PATH, our own folder) and gets a `MediaConverter` base with three converters. The CLI gets `convertly install`, which downloads a pinned, hash-checked build, and offers it when a conversion needs it. The worker's slow image installs ffmpeg from Debian.

**Tech Stack:** Python 3.14, Pydantic, Click, questionary, ffmpeg 7 to 9, `imageio-ffmpeg` 0.8.2 wheels as the binary source (never imported).

**Spec:** [`docs/superpowers/specs/2026-12-19-video-ffmpeg-design.md`](../specs/2026-12-19-video-ffmpeg-design.md)

## Global Constraints

- One PR, on branch `denys/feat/be/video-ffmpeg`. Paths are relative to `src/backend` unless they start with `docs/`, `.github/`, `src/` or name a root file. Run `uv run ...` from `src/backend`.
- Order of lookup: `CONVERTLY_FFMPEG_PATH`, PATH (never the current folder), our own copy. A setting that points to nothing is an error.
- Nothing is downloaded without a "yes" or an explicit `convertly install ffmpeg`. Never ask with `--json`, `--quiet`, `--dry-run` or without a terminal.
- Nothing from a download runs before the wheel's SHA-256 matched.
- Never change PATH, the registry or convertly's Python environment. No new Python dependency.
- Nothing calls `ffprobe`. Converters start programs only through `run_tool`. Use only flags that ffmpeg 7 and 9 share.
- Core holds no download code.
- Settings: `CONVERTLY_MAX_MEDIA_SECONDS` = 3600, `CONVERTLY_MEDIA_TIMEOUT_SECONDS` = 900.
- Repository rules: LF, UTF-8, never `--no-verify`, generated API files only through `make api-types`, Conventional Commits.

## Review Focus

1. Ctrl+C during an encode: ffmpeg runs in its own process group on Windows, so it must be killed and not go on in the background (Task 2).
2. Phone video: portrait by rotation metadata, odd dimensions after a resize. The result is upright and encodes (Task 7).
3. A file with cover art or without sound: the cover is not a video stream, and missing sound is an error only for `soundtrack` (Tasks 6 and 7).
4. `start` past the end of the file: a message naming the real length, not "produced no output" (Task 6).
5. No disk space, or our ffmpeg in use while it is replaced or removed on Windows: a one-line error, and the old copy still works (Task 3).

## Files

| File | Responsibility |
|:--|:--|
| `core/convertly_core/framework/programs.py` (new) | where programs are: our folder and the lookup order |
| `core/convertly_core/framework/requirements.py` | `Program` uses that lookup; `managed` programs |
| `core/convertly_core/framework/process.py` | streamed lines, accepted exit codes, separate CPU limit, kill on any error |
| `cli/convertly_cli/install/builds.py` (new, generated) | the pinned wheels: URL, size, SHA-256 |
| `cli/convertly_cli/install/installer.py` (new) | pick a build, download, verify, place, remove |
| `cli/convertly_cli/install/command.py` (new) | `convertly install` |
| `cli/convertly_cli/install/offer.py` (new) | the question during a conversion |
| `.github/scripts/ffmpeg_builds.py` (new) | regenerate `builds.py` from PyPI |
| `core/convertly_core/formats/{video,audio}.py` | the new formats |
| `core/convertly_core/framework/options.py` | `Timestamp`, `Bitrate` |
| `core/convertly_core/converters/media/` (new) | `probe.py`, `base.py`, `video.py`, `soundtrack.py` |

---

### Task 1: Find ffmpeg

**Files:**
- Create: `core/convertly_core/framework/programs.py`
- Modify: `core/convertly_core/framework/requirements.py`, `core/convertly_core/core_settings.py`, `.env.example`
- Test: `core/tests/framework/test_programs.py`, `core/tests/framework/test_requirements.py`

**Interfaces:**
- Produces, in `programs.py`:
  - `tools_dir(env: Mapping[str, str] = os.environ) -> Path`: `$CONVERTLY_TOOLS_DIR`, else `<base>/convertly/tools` with base `%LOCALAPPDATA%`, `~/Library/Application Support`, or `$XDG_DATA_HOME` / `~/.local/share` (a relative XDG value is ignored, as in `completion/cache.py`)
  - `managed_path(name: str) -> Path`: `tools_dir()/name/name`, with `.exe` on Windows
  - `@dataclass(frozen=True, slots=True) Found(path: Path, origin: Literal["setting", "path", "managed"])`
  - `locate(name: str) -> Found | None`
  - `class ProgramPathError(Exception)`: the setting points to nothing
- Produces: `Program.managed: bool = False`, `Program.locate() -> Found | None`, `CoreSettings.ffmpeg_path: Path | None = None`.

- [ ] **Step 1: Write the failing tests.** `make_program(folder, name)` writes an executable file (`name.exe` on Windows). Each test points `CONVERTLY_TOOLS_DIR` and `PATH` at its own folders.

```python
def test_setting_wins():            assert locate("ffmpeg") == Found(setting, "setting")
def test_path_before_managed():     assert locate("ffmpeg").origin == "path"
def test_managed_is_the_fallback(): assert locate("ffmpeg") == Found(managed_path("ffmpeg"), "managed")
def test_nothing_found():           assert locate("ffmpeg") is None
def test_current_folder_is_never_searched():   # ffmpeg in the cwd, PATH holds an empty folder
    assert locate("ffmpeg") is None
def test_relative_path_entries_are_skipped():  # PATH=".", ffmpeg in the cwd
    assert locate("ffmpeg") is None
def test_broken_setting_is_an_error():
    with pytest.raises(ProgramPathError): locate("ffmpeg")

# test_requirements.py
def test_managed_program_names_our_command():
    assert Program("ffmpeg", managed=True).missing_reason() == (
        "ffmpeg not found on PATH (install: convertly install ffmpeg)")
def test_broken_setting_reason():
    assert reason == f"CONVERTLY_FFMPEG_PATH points to {path}, which is not a program"
```

- [ ] **Step 2:** Run `uv run pytest core/tests/framework/test_programs.py core/tests/framework/test_requirements.py -q`. Expected: FAIL, no module `programs`.
- [ ] **Step 3: Implement.** Search PATH by calling `shutil.which(name, path=entry)` per absolute entry and accept a hit only when its parent is that entry: on Windows `which` tries the current folder first whatever `path` says. The setting is `getattr(core_settings, f"{name}_path", None)`. `Program.missing_reason`, `version` and `install_hint` go through `locate`; existing tests that patch `r.shutil.which` patch `locate` instead. Document `CONVERTLY_FFMPEG_PATH` in `.env.example`.
- [ ] **Step 4:** Run the same command plus `uv run pytest cli/tests/doctor -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(be): find programs by setting, path and own folder`.

### Task 2: Stream output from `run_tool`

**Files:**
- Modify: `core/convertly_core/framework/process.py`
- Test: `core/tests/framework/test_process.py`

**Interfaces:**
- Produces: `run_tool(args, *, timeout=None, cwd=None, cpu_seconds: float | None = None, ok_codes: Collection[int] = (0,), on_line: Callable[[str], None] | None = None)`. `cpu_seconds` defaults to the timeout. With `on_line`, every stdout line goes to it in the calling thread while the program runs, and the returned `stdout` is empty.

- [ ] **Step 1: Write the failing tests**, with `sys.executable -c` as the program:

```python
def test_lines_arrive_while_it_runs():  # prints "a", flushes, sleeps 1 s, prints "b"
    assert seen == ["a", "b"]; assert times[1] - times[0] > 0.5
def test_ok_codes():                    # the program exits with 1
    assert run_tool(argv, ok_codes=(0, 1)).returncode == 1
def test_cpu_seconds_is_separate():     # limited_argv patched to record; timeout=10, cpu_seconds=40
    assert recorded["cpu_seconds"] == 40
@pytest.mark.parametrize("error", [InputTooLargeError("x"), KeyboardInterrupt()])
def test_error_in_callback_kills_the_program(error):
    # the program appends to a file every 0.1 s
    assert size_one_second_after_the_raise == size_at_the_raise
def test_ctrl_c_without_callback_kills_the_program():  # is_cancelled patched to raise KeyboardInterrupt
    assert size_one_second_after_the_raise == size_at_the_raise
def test_timeout_with_on_line():        # prints without pause: ToolTimeoutError
def test_cancel_with_on_line():         # ConversionCancelledError
def test_large_stderr_with_on_line():   # 1 MB on stderr: finishes, no deadlock
```

- [ ] **Step 2:** Run `uv run pytest core/tests/framework/test_process.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** With `on_line`, one thread per pipe: the stdout thread puts decoded lines in a `queue.SimpleQueue`, the stderr thread collects its text. The calling thread takes lines with a `_POLL_SECONDS` timeout and checks deadline and cancel on every turn, also while lines keep coming. In both modes any `BaseException` while waiting calls `_kill_tree` before it propagates.
- [ ] **Step 4:** Run the same command. Expected: PASS.
- [ ] **Step 5:** Commit `feat(be): stream a tool's output and stop it on ctrl+c`.

### Task 3: `convertly install`

**Files:**
- Create: `.github/scripts/ffmpeg_builds.py`, `.github/scripts/test_ffmpeg_builds.py`, `cli/convertly_cli/install/{__init__,builds,installer,command}.py`
- Modify: `cli/convertly_cli/app.py`, `cli/convertly_cli/convert/download.py` (rename `_opener` to `opener`), `cli/convertly_cli/doctor/command.py`, `cli/tests/conftest.py`
- Test: `cli/tests/install/test_installer.py`, `cli/tests/install/test_command.py`, `cli/tests/doctor/test_doctor.py`

**Interfaces:**
- Consumes: `tools_dir`, `managed_path`, `locate`, `Found` (Task 1).
- Produces:
  - `builds.py`: `@dataclass(frozen=True, slots=True) Build(url: str, size: int, sha256: str, version: str)` and `FFMPEG: dict[str, Build]` with the keys `windows-x86_64`, `windows-aarch64`, `macos-x86_64`, `macos-aarch64`, `linux-x86_64`, `linux-aarch64`
  - `installer.py`: `build_for_this_system() -> Build | None`, `install(build: Build, *, progress: ProgressCallback) -> Path`, `remove() -> bool`, `installed_version() -> str | None`, `class InstallError(Exception)`

- [ ] **Step 1: The script.** `ffmpeg_builds.py 0.8.2` reads `https://pypi.org/pypi/imageio-ffmpeg/0.8.2/json`, takes the six wheels by tag and writes `builds.py` in ruff's format. `version` comes from `FNAME_PER_PLATFORM` in the sdist's `_definitions.py` (`ffmpeg-win-x86_64-v9.0.2.exe` gives `9.0.2`), parsed as text, never imported. Standard library only. Its test feeds saved data and asserts six entries, no `win32`, and an error when a wheel is missing. Run it to create `builds.py`.
- [ ] **Step 2: Write the failing installer tests.** A local `http.server` serves a small wheel whose `imageio_ffmpeg/binaries/ffmpeg-x` is a stand-in program; the call that runs `-version` is patched where the platform cannot run a stand-in. The CLI `conftest.py` sets `CONVERTLY_TOOLS_DIR` to a temporary folder for every test.

```python
def test_install_places_the_program():
    assert locate("ffmpeg").origin == "managed"; assert installed_version() == "9.0.2"
def test_wrong_hash_never_runs_anything():   # InstallError "does not match"; the -version call never happened
@pytest.mark.parametrize("broken", ["wrong_hash", "cut_off", "http_404", "no_member", "does_not_run", "disk_full"])
def test_a_failure_keeps_the_old_copy(broken):
    assert managed_path("ffmpeg").read_bytes() == old; assert temporary_files() == []
def test_ctrl_c_leaves_nothing():            # KeyboardInterrupt from progress
    assert temporary_files() == []
@pytest.mark.parametrize("action", [install_again, remove])
def test_a_program_in_use(action):           # the rename or unlink raises PermissionError
    # InstallError "ffmpeg is in use; stop running conversions and try again"
    assert managed_path("ffmpeg").read_bytes() == old
def test_remove():                           assert remove() is True; assert remove() is False
@pytest.mark.parametrize(("system", "machine", "libc", "key"), [
    ("win32", "win-amd64", "", "windows-x86_64"), ("win32", "win-arm64", "", "windows-aarch64"),
    ("win32", "win32", "", None), ("darwin", "arm64", "", "macos-aarch64"),
    ("linux", "x86_64", "2.28", "linux-x86_64"), ("linux", "x86_64", "2.27", None),
    ("linux", "x86_64", "", None)])          # an empty libc version is musl
def test_build_for_this_system(system, machine, libc, key)
```

- [ ] **Step 3:** Run `uv run pytest cli/tests/install -q`. Expected: FAIL.
- [ ] **Step 4: Implement `installer.py`.** The temporary folder is inside `tools_dir()`, so the last step is a rename. Read at most `build.size` + 1 bytes. On Windows the key comes from `sysconfig.get_platform()`, so x64 Python on ARM gets the x64 build. `ffmpeg.json` next to the program holds `{"version": ...}`.
- [ ] **Step 5: Write the failing command tests.**

| Command | Expected |
|:--|:--|
| `install` | lists ffmpeg as `not installed`, `on PATH: <path>` or `installed 9.0.2` |
| `install ffmpeg` | exit 0, `ffmpeg 9.0.2 installed` |
| `install ffmpeg`, already on PATH | exit 0, `ffmpeg is already on PATH: <path>`, nothing downloaded |
| `install ffmpeg --force`, on PATH | installs, and says that the one on PATH still comes first |
| `install ffmpeg --remove` | exit 0; `nothing to remove` when there is no copy |
| `install --remove` | exit 2 |
| `install pandoc` | exit 2, names ffmpeg as the only choice |
| `install ffmpeg --json` | `{"program": "ffmpeg", "version": "9.0.2", "path": "...", "changed": true}` |
| `install ffmpeg`, no build for this system | exit 5 and the package manager command (`winget install ffmpeg`, `brew install ffmpeg`, or "use your package manager") |
| `doctor` | the ffmpeg row has its path and origin, also in `--json` as `path` and `origin` |

- [ ] **Step 6: Implement `command.py`**, register it in `app.py`, show the download with the existing `progress(mode)`, and call `requirements.clear_cache()` after a change. `InstallError` ends through `Printer.fail` with `ErrorCode.MISSING_TOOL`.
- [ ] **Step 7:** Run `uv run pytest cli/tests -q`, and from the repo root `uv run --no-project --python 3.14 --with pytest pytest .github/scripts -q -p no:cacheprovider`. Expected: PASS.
- [ ] **Step 8:** Commit `feat(be): add convertly install for a pinned ffmpeg`.

### Task 4: Offer it during a conversion

**Files:**
- Create: `cli/convertly_cli/install/offer.py`
- Modify: `core/convertly_core/framework/catalog.py`, `cli/convertly_cli/convert/{command,batch,prompts,suggest}.py`
- Test: `cli/tests/install/test_offer.py`, `core/tests/framework/test_catalog.py`, `cli/tests/convert/test_prompts.py`

**Interfaces:**
- Consumes: `build_for_this_system`, `install`, `InstallError` (Task 3), `Program.managed` (Task 1).
- Produces:
  - `catalog.installable(cls: type[Converter]) -> Program | None`: the managed program that is the converter's only missing requirement, None when its setting is broken; `Target.installable: str | None = None` carries its name
  - `suggest.pickable_targets(source: str) -> list[str]`: available targets, then installable ones
  - `offer.ensure(classes: Iterable[type[Converter]], printer: Printer, *, can_prompt: bool) -> None`

- [ ] **Step 1: Write the failing tests** with a registered throwaway converter that has `requires=(Program("ffmpeg", managed=True),)`; `offer._confirm` and `installer.install` are patched.

```python
def test_yes_installs_then_converts():  assert r.exit_code == 0; assert installs == 1
def test_no_fails_with_the_command():   assert r.exit_code == 5; assert "convertly install ffmpeg" in r.stderr
@pytest.mark.parametrize("args", [["--json"], ["--quiet"], ["--dry-run"], []])  # [] runs without a terminal
def test_never_asks(args):              assert asked == 0
def test_batch_asks_once():             # three files
    assert asked == 1; assert converted == 3
def test_batch_no_fails_only_those():   # the video items fail with missing_tool, the images convert
def test_no_build_for_this_system():    assert asked == 0
def test_failed_download():             # InstallError: exit 5 with its message
def test_picker_keeps_installable_targets_selectable():
    assert choice.disabled is None; assert choice.title == "webm (needs ffmpeg, 39 MB download)"
def test_typed_options_fit_an_installable_target():  # an option and no target: the target is still offered
```

- [ ] **Step 2:** Run `uv run pytest cli/tests/install/test_offer.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** The question is exactly this, with `build.size` in whole MB:

```
ffmpeg is needed for video and was not found on PATH.
Download it now (39 MB, GPL build from PyPI)? [Y/n]
```

`ensure` runs once the target and options are known: in `convert` before `_notify_starting`, in `batch` before `plan_batch`, never in a dry run. The single-file, batch and wizard pickers use `pickable_targets` when prompting is allowed, and `_try_target` validates with `check_requirements=False`. Error messages and `info` keep listing `available_targets`.
- [ ] **Step 4:** Run `uv run pytest cli/tests core/tests/framework -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(be): offer to download ffmpeg when a conversion needs it`.

### Task 5: Formats

**Files:**
- Modify: `core/convertly_core/formats/video.py`, `core/convertly_core/formats/audio.py`
- Test: `core/tests/formats/test_formats.py`

**Interfaces:**
- Produces the formats `mov`, `m4v`, `avi`, `flv`, `wmv`, `mpeg` (alias `mpg`, extensions `.mpeg`, `.mpg`), `ts` (`.ts`, `.mts`), `3gp` (class `ThreeGp`), `ogv`, `m4a`, `opus`.

- [ ] **Step 1: Write the failing tests** by extending the existing tables:

| Head | Format |
|:--|:--|
| `ftyp` with major brand `qt  ` | mov |
| `moov`, `mdat` or `wide` at offset 4, no `ftyp` | mov |
| `ftyp` with major brand `M4V `, `M4VH` or `M4VP` | m4v |
| `ftyp` with major brand `3gp4`, `3gp5`, `3gp6` or `3g2a` | 3gp |
| `ftyp` with major brand `M4A ` | m4a |
| `RIFF....AVI ` | avi |
| `FLV\x01` | flv |
| `30 26 B2 75 8E 66 CF 11 A6 D9 00 AA 00 62 CE 6C` | wmv |
| `00 00 01 BA` | mpeg |
| `0x47` at 0, 188, 376 and 564 | ts |
| `OggS` page with `\x80theora` | ogv |
| `OggS` page with `OpusHead` | opus |

Near misses: one `0x47` byte and then text is not ts; `OggS` with `\x01vorbis` stays ogg; `RIFF....WAVE` stays wav; AVIF and HEIC stay unknown; an MP4 with `M4V ` only among its compatible brands stays mp4. `test_other_iso_media_is_not_mp4` keeps only the brands that still have no format.
- [ ] **Step 2:** Run `uv run pytest core/tests/formats -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** ogv and opus get a higher `priority` than ogg, whose magic matches both. Labels: `MOV`, `M4V`, `AVI`, `FLV`, `WMV`, `MPEG`, `MPEG-TS`, `3GP`, `OGV`, `M4A`, `Opus`.
- [ ] **Step 4:** Run `uv run pytest core/tests cli/tests -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(be): detect more video and audio formats`.

### Task 6: `MediaConverter` base

**Files:**
- Create: `core/convertly_core/converters/media/{__init__,probe,base}.py`
- Modify: `core/convertly_core/framework/options.py`, `core/convertly_core/core_settings.py`, `.env.example`, `core/tests/conftest.py`
- Test: `core/tests/converters/media/test_probe.py`, `core/tests/converters/media/test_base.py`, `core/tests/framework/test_options.py`

**Interfaces:**
- Consumes: `locate` (Task 1), `run_tool` with `on_line`, `ok_codes`, `cpu_seconds` (Task 2), the formats (Task 5).
- Produces:
  - `options.py`: `Timestamp` (float seconds; accepts `2`, `"2.5"`, `"1:30"`, `"0:01:30.5"`) and `Bitrate` (int kbit/s, 32 to 512; accepts `192` and `"192k"`, serializes as `"192k"`)
  - `probe.py`: `@dataclass(frozen=True, slots=True) MediaInfo(duration: float | None, has_video: bool, has_audio: bool)`, `parse_probe(stderr: str) -> MediaInfo`
  - `base.py`: `FFMPEG = Program("ffmpeg", version_args=("-version",), managed=True)`, `VIDEO_SOURCES: frozenset[str]` (the 12 sources of `video`), and the abstract `MediaConverter(Converter)` with `requires = (FFMPEG,)`, `queue = "slow"`, the option `strip_metadata: bool = True`, and
    - `_probe(self, src: Path) -> MediaInfo`
    - `_encode(self, src: Path, out: Path, args: Sequence[str], *, info: MediaInfo, start: float | None = None, duration: float | None = None, extra_inputs: Sequence[Path] = (), span: tuple[float, float] = (0.0, 1.0)) -> None`
  - core `conftest.py`: the fixture `ffmpeg` (skips with "ffmpeg is not installed") and `make_video(name="in.mp4", *, seconds=5, size="320x240", audio=True, args=()) -> Path`, made with `lavfi` `testsrc2` and `sine`
  - settings `max_media_seconds: float = 3600` and `media_timeout_seconds: float = 900`, both above 0

- [ ] **Step 1: Write the failing tests.** `test_probe.py` uses saved ffmpeg output and needs no ffmpeg:

```python
assert parse_probe(MP4) == MediaInfo(duration=5.02, has_video=True, has_audio=True)
assert parse_probe(LIVE_WEBM).duration is None          # "Duration: N/A"
assert parse_probe(MP3_WITH_COVER).has_video is False   # "(attached pic)"
assert parse_probe(TITLE_LIKE_A_STREAM).has_audio is False  # a title tag says "Stream #0:1: Audio: aac"
```

`test_base.py` uses a small converter defined in the test:

```python
def test_command_is_locked_down():   # run_tool patched to record
    assert args[0] == str(locate("ffmpeg").path)
    assert input_options(args) >= {("-protocol_whitelist", "file,pipe"), ("-f", "mov")}
    assert args[args.index("-i") + 1] == f"file:{src.absolute()}"
def test_playlist_posing_as_ts_reads_nothing():   # a ConvertlyError, and no output holds the other file
@pytest.mark.parametrize("name", ["-i.mp4", "видео 1.mp4", "a%03d.mp4", "a'b.mp4"])
def test_names(name):                 assert result.output.stat().st_size > 0
def test_too_long_is_refused_before_encoding():   # max_media_seconds=3, 5 s input: InputTooLargeError
def test_a_short_part_of_a_long_file_is_fine():   # the same limit with duration=2 converts
def test_unknown_length_stops_at_the_limit():     # probe gives None: InputTooLargeError
def test_start_past_the_end():        # InvalidInputError "start is 60 s, but the file is 5 s long"
def test_progress_rises():            assert fractions == sorted(fractions); assert len(fractions) > 2
def test_missing_encoder():           # stderr "Unknown encoder 'libx264'": names libx264 and CONVERTLY_FFMPEG_PATH
def test_errors_hide_paths():         assert str(tmp_path) not in str(err.value)
def test_threads():                   # "-threads 4" with tool_memory_limit set, else the CPU count
def test_limits():                    # run_tool gets timeout=900 and cpu_seconds=900 * threads
```

- [ ] **Step 2:** Run `uv run pytest core/tests/converters/media core/tests/framework/test_options.py -q`. Expected: FAIL. These tests need a real ffmpeg: if this machine has none, run `uv run convertly install ffmpeg` (Task 3) first.
- [ ] **Step 3: Implement.** Probe with `ok_codes=(0, 1)`. Forced demuxers: `mov` for mp4, mov, m4v and 3gp; `matroska` for mkv and webm; `asf` for wmv; `mpegts` for ts; `ogg` for ogv; the format's own name for the rest. Common arguments: `-hide_banner -nostdin -nostats -y -progress pipe:1`, `-ss` before `-i`, `-t` as an output option, `-map_metadata -1 -map_chapters -1` with `strip_metadata` and `-map_metadata 0` without. Progress reads `out_time_us`, ignores `N/A`, and maps it into `span`.
- [ ] **Step 4:** Run the same command. Expected: PASS, none skipped.
- [ ] **Step 5:** Commit `feat(be): add the ffmpeg converter base`.

### Task 7: The three converters

**Files:**
- Create: `core/convertly_core/converters/media/{video,soundtrack}.py`
- Modify: `core/convertly_core/converters/__init__.py`
- Test: `core/tests/converters/media/test_video.py`, `core/tests/converters/media/test_soundtrack.py`

**Interfaces:**
- Consumes: everything Task 6 produces, `Resizable`, `only_for`.
- Produces: `VideoConverter` (`video`), `AnimationConverter` (`animation`) and `SoundtrackConverter` (`soundtrack`), with the sources, targets and options of the spec's tables.

- [ ] **Step 1: Write the failing tests.**

```python
@pytest.mark.parametrize("target", ["mp4", "webm", "mkv", "mov", "avi", "gif", "webp"])
def test_video_targets(target):       assert detect_format(result.output) == target
@pytest.mark.parametrize("target", ["mp3", "m4a", "ogg", "opus", "wav", "flac"])
def test_soundtrack_targets(target):  assert detect_format(result.output) == target
@pytest.mark.parametrize("target", ["mp4", "webm", "mkv", "mov", "avi"])
def test_gif_to_video(target):        assert detect_format(result.output) == target
@pytest.mark.parametrize("source", sorted(VIDEO_SOURCES))
def test_every_source_converts(source):   # to mp4; the sample is made by ffmpeg
def test_trim():                      # start=2 duration=3
    assert 2.8 <= length <= 3.2
def test_resize_never_upscales():     # 320x240 with resize=640x640
    assert size == (320, 240)
def test_odd_resize():                # 322x242 with resize=101x101
    assert size[0] % 2 == size[1] % 2 == 0; assert max(size) <= 101
def test_rotated_phone_video():       # 320x240 with a 90 degree display matrix
    assert size == (240, 320)
def test_mute():                      assert not info.has_audio
def test_video_without_sound():       # mp4 works; soundtrack raises InvalidInputError "has no sound"
def test_audio_only_file():           # a wmv holding only audio: InvalidInputError "has no video"
def test_gif_defaults():              # from 1280x720 at 30 fps
    assert (width, fps) == (480, 12)
def test_webp_defaults():             assert width == 640   # from 1280x720
def test_gps_is_removed():            # the location tag is gone, and kept with strip_metadata=False
def test_crf_is_rejected_for_avi():   # "crf only applies to mkv, mov, mp4, webm output"
def test_audio_bitrate_is_rejected_for_flac():   # InvalidOptionsError
def test_pixel_format():              # a yuv444p input gives a yuv420p mp4
```

- [ ] **Step 2:** Run `uv run pytest core/tests/converters/media -q`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** Encoder settings, with `preset` as fast / medium / slow:

| Target | Arguments |
|:--|:--|
| mp4, mov, mkv | `libx264 -crf 23 -pix_fmt yuv420p`, preset `veryfast` / `medium` / `slow`; `aac` 160k; `-movflags +faststart` for mp4 and mov |
| webm | `libvpx-vp9 -crf 32 -b:v 0 -row-mt 1 -deadline good -pix_fmt yuv420p`, `-cpu-used` 5 / 3 / 1; `libopus` 128k |
| avi | `mpeg4 -q:v 4`; `libmp3lame` 192k |
| gif | run 1 `palettegen` to a PNG (`span` 0 to 0.4), run 2 `paletteuse` with that PNG as the extra input, `-loop 0` |
| webp | `libwebp_anim -quality 75 -loop 0` |
| mp3, m4a, ogg, opus, wav, flac | `libmp3lame` 192k, `aac` 192k, `libvorbis` 160k, `libopus` 128k, `pcm_s16le`, `flac` |

Map `0:V:0` (the capital V leaves out cover art) and `0:a:0?`. Scale to `min(W,iw)` by `min(H,ih)` with `force_original_aspect_ratio=decrease:force_divisible_by=2`; the gif and webp caps use the same filter with only a width. Ranges: `crf` 0 to 51, `fps` above 0 up to 120, `duration` above 0.
- [ ] **Step 4:** Run `uv run pytest -q`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(be): convert video, gif and soundtracks with ffmpeg`.

### Task 8: Services and CI

**Files:**
- Modify: `worker/Dockerfile`, `worker/sandbox_check.py`, `core/convertly_core/settings.py`, `api/convertly_api/system/{schemas,service}.py`, `Makefile`, `.github/workflows/ci.yml`, and the generated `docs/openapi.json` and `src/frontend/src/lib/api/schema.d.ts`
- Test: `core/tests/test_settings.py` and the API's existing `/limits` test

**Interfaces:**
- Produces: `LimitsOut.max_media_duration: float` (seconds, example `3600.0`).

- [ ] **Step 1: Write the failing tests.** `GET /api/v1/limits` returns `max_media_duration == 3600`. Service settings with `CONVERSION_TIMEOUT_SECONDS` below `CONVERTLY_MEDIA_TIMEOUT_SECONDS` are refused with a message naming both.
- [ ] **Step 2:** Run both test files. Expected: FAIL.
- [ ] **Step 3: Implement** the settings check and the field, then run `make api-types`.
- [ ] **Step 4: Worker image.** Install Debian's `ffmpeg` in the `slow` stage as root, then return to `USER 10001:10001`. Add `check_video` to `sandbox_check.py`: make 2 s of 1920x1080 with `testsrc2` and convert it to mp4 and webm through the engine in `/data/work`. With `WORKER_QUEUE=slow` a missing ffmpeg is a failure; on `fast` the check is skipped.
- [ ] **Step 5: Run it for both stages.** `make sandbox-check` runs `worker`, then `worker-slow`. The image CI builds is the `slow` stage, so its check gets `-e WORKER_QUEUE=slow`, `--memory 4g` and `CONVERTLY_TOOL_MEMORY_LIMIT=2GB`. The `[BE] Tests` job installs ffmpeg with apt before pytest.
- [ ] **Step 6:** Run `make sandbox-check`. Expected: every line `ok`, with `check_video` in the slow worker. If 1080p does not fit into 2 GB, lower the thread cap from Task 6, not the sandbox.
- [ ] **Step 7:** Run `make check`. Expected: PASS.
- [ ] **Step 8:** Commit `feat(shared): run video conversions in the slow worker`.

### Task 9: Docs and the Windows run

**Files:**
- Create: `docs/cli/install.md`
- Modify: `docs/cli/README.md`, `docs/cli/doctor.md`, `docs/cli/convert.md`, `docs/howto/extend-core.md`, `docs/howto/development.md`, `docs/info/core-architecture.md`, `AGENTS.md`, `src/backend/AGENTS.md`, the spec and this plan (status `Done`)

- [ ] **Step 1: Write the docs.** `install.md`: the command, where the copy lives, the lookup order, the GPL note, removal. `extend-core.md`: `managed` programs, `on_line`, `cpu_seconds`. `development.md`: updating the pin with `ffmpeg_builds.py`. The worker paragraph of `AGENTS.md`: video runs on `slow`.
- [ ] **Step 2: Run the whole flow on Windows** in a real terminal with no ffmpeg on PATH, and record the results for the PR:
  1. `convertly "D:\тест папка\клип 1.mp4" -t webm`, answer yes: it downloads, converts, and the result plays.
  2. The same file to mp3 and gif: no question.
  3. Ctrl+C during a long encode: no `ffmpeg.exe` is left running and no partial output.
  4. `convertly doctor` shows the path, and the right-click menu offers video targets.
  5. `convertly install ffmpeg --remove`, then `convertly clip.mp4 -t webm --json`: exit 5, no question.
- [ ] **Step 3:** Run `make check`. Expected: PASS.
- [ ] **Step 4:** Commit `docs(be): describe video conversion and convertly install`.
