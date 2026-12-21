"""Install the built CLI the way a user does and convert a file with it.

Everything happens in a temporary folder, away from the checkout. Both wheels are installed by
path, so a copy of the same version on PyPI is never used by mistake; every other package comes
from PyPI as usual. DIST holds one wheel of `convertly-cli` and one of `convertly-core`:

    uv run --no-project --python 3.14 python .github/scripts/smoke_cli.py DIST --installer uv --target-python 3.15
"""

import argparse
import configparser
import json
import os
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

PIPX = "pipx@1.21.5"
TIMEOUT = 600


class SmokeError(Exception):
    """The built CLI does not work; the message says what went wrong."""


def find_wheels(dist: Path) -> tuple[Path, Path]:
    """The CLI wheel and the core wheel in `dist`."""
    wheels = []
    for name in ("convertly_cli", "convertly_core"):
        found = sorted(dist.glob(f"{name}-*.whl"))
        if len(found) != 1:
            names = ", ".join(path.name for path in found) or "none"
            raise SmokeError(f"expected exactly one {name} wheel in {dist}, found: {names}")
        wheels.append(found[0].resolve())
    return wheels[0], wheels[1]


def png_bytes(size: int) -> bytes:
    """A `size` x `size` RGB gradient as a PNG file."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(
        b"\0" + b"".join(bytes((x * 255 // size, y * 255 // size, 128)) for x in range(size))
        for y in range(size)
    )
    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def show(text: str) -> None:
    """Print `text`, with `?` for what the console cannot encode (pipx prints emoji)."""
    encoding = sys.stdout.encoding or "utf-8"
    print(text.encode(encoding, "replace").decode(encoding), flush=True)


def run(command: list[str], cwd: Path, env: dict[str, str]) -> str:
    """Run `command`, show its output and return its stdout."""
    show(f"$ {' '.join(command)}")
    done = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=TIMEOUT,
        check=False,
    )
    show(done.stdout + done.stderr)
    if done.returncode != 0:
        raise SmokeError(f"exit status {done.returncode} from: {' '.join(command)}")
    return done.stdout


def install(
    installer: str, version: str, cli: Path, core: Path, work: Path, env: dict[str, str]
) -> Path:
    """Install both wheels on Python `version` and return the installed command."""
    if installer == "uv":
        run(["uv", "tool", "install", "--python", version, str(cli), "--with", str(core)], work, env)
    else:
        run(["uv", "python", "install", version], work, env)
        python = run(["uv", "python", "find", version], work, env).strip()
        command = ["uvx", PIPX, "install", "--python", python, "--preinstall", str(core), str(cli)]
        run(command, work, env)
    return work / "bin" / ("convertly.exe" if sys.platform == "win32" else "convertly")


def check_windowless(env_dir: Path, platform: str) -> None:
    """Check that `convertlyw`, which the right-click menu starts, was installed. It is never run."""
    found = list(env_dir.rglob("convertly_cli-*.dist-info/entry_points.txt"))
    entry_points = configparser.ConfigParser(delimiters=("=",))
    entry_points.read(found, "utf-8")
    if not entry_points.has_option("gui_scripts", "convertlyw"):
        raise SmokeError("the installed convertly-cli has no convertlyw entry point")
    if platform == "win32" and not list(env_dir.rglob("Scripts/convertlyw.exe")):
        raise SmokeError(f"no Scripts/convertlyw.exe in {env_dir}")


def check(
    convertly: Path, python: str, cli: Path, core: Path, work: Path, env: dict[str, str]
) -> None:
    """Use the installed command and raise a SmokeError at the first thing that is wrong."""
    sources = [
        json.loads(path.read_text("utf-8"))["url"]
        for path in (work / "env").rglob("convertly_core-*.dist-info/direct_url.json")
    ]
    if len(sources) != 1 or not sources[0].endswith(f"/{core.name}"):
        raise SmokeError(f"convertly-core was not installed from {core.name}: {sources}")

    check_windowless(work / "env", sys.platform)

    wanted = cli.name.split("-")[1]
    version = run([str(convertly), "--version"], work, env).strip()
    if version != wanted:
        raise SmokeError(f"convertly --version prints {version!r}, the wheel is {wanted}")
    # A real download, so this also checks the pinned link and its SHA-256 on this system.
    for program in ("ffmpeg", "pandoc"):
        run([str(convertly), "install", program, "--force"], work, env)
    env["PATH"] = os.pathsep.join([str(work / "tools" / "pandoc"), env["PATH"]])
    report = json.loads(run([str(convertly), "doctor", "--strict", "--json"], work, env))
    if not report["convertly"]["python"].startswith(f"{python}."):
        raise SmokeError(f"installed on Python {report['convertly']['python']}, not {python}")

    (work / "in.png").write_bytes(png_bytes(64))
    for target in ("jpg", "webp"):
        run([str(convertly), "convert", "in.png", "-t", target], work, env)
        output = work / f"in.{target}"
        data = output.read_bytes() if output.is_file() else b""
        is_jpg = data.startswith(b"\xff\xd8\xff")
        is_webp = data.startswith(b"RIFF") and data[8:12] == b"WEBP"
        if not (is_jpg if target == "jpg" else is_webp):
            raise SmokeError(f"{output.name} is missing or not a {target} file")

    run([str(convertly), "convert", "in.png", "-t", "gif"], work, env)
    run([str(convertly), "convert", "in.gif", "-t", "mp4"], work, env)
    video = work / "in.mp4"
    if not video.is_file() or video.read_bytes()[4:8] != b"ftyp":
        raise SmokeError("in.mp4 is missing or not an mp4 file")
    (work / "sample.md").write_text("# A sample document\n", encoding="utf-8")
    run([str(convertly), "convert", "sample.md", "-t", "docx"], work, env)
    for program in ("ffmpeg", "pandoc"):
        run([str(convertly), "uninstall", program], work, env)


def smoke(dist: Path, installer: str, python: str) -> None:
    cli, core = find_wheels(dist)
    # Windows can hold the installed files for a moment after the last command.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        work = Path(folder).resolve()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CONVERTLY_", "PYTHON"))}
        env |= {
            "CONVERTLY_CACHE_DIR": str(work / "cache"),
            "CONVERTLY_TOOLS_DIR": str(work / "tools"),
            "UV_TOOL_DIR": str(work / "env"),
            "UV_TOOL_BIN_DIR": str(work / "bin"),
            "PIPX_HOME": str(work / "env"),
            "PIPX_BIN_DIR": str(work / "bin"),
        }
        convertly = install(installer, python, cli, core, work, env)
        check(convertly, python, cli, core, work, env)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install the built CLI and convert a file.")
    parser.add_argument("dist", type=Path, help="folder with the two wheels")
    parser.add_argument("--installer", choices=("uv", "pipx"), required=True)
    parser.add_argument("--target-python", default="3.14", help="Python to install on")
    args = parser.parse_args(argv)
    try:
        smoke(args.dist, args.installer, args.target_python)
    except SmokeError as exc:
        print(f"smoke_cli: {exc}", file=sys.stderr)
        return 1
    print(f"smoke_cli: the CLI installed with {args.installer} works on Python {args.target_python}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
