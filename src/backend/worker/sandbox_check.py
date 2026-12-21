"""Check that the worker container's sandbox holds. Run inside the worker image.

    docker compose -f docker-compose.prod.yml run --rm --no-deps worker python /app/worker/sandbox_check.py

Prints ``ok <check>`` per passed check, ``skip <check>: <reason>`` for one that does not apply, and stops at the first failure with ``FAIL <check>: <reason>``
(exit 1). Needs ``CONVERTLY_TOOL_MEMORY_LIMIT`` and ``WORKER_QUEUE`` in the environment, like the
compose files set them. The same for ``worker-slow``, which also converts a video.
"""

import errno
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from convertly_core import convert
from convertly_core.core_settings import core_settings
from convertly_core.errors import ConversionFailedError, ConvertlyError, ToolTimeoutError
from convertly_core.framework import run_tool

if TYPE_CHECKING:
    from types import FunctionType

_UID = 10001
_WORK_DIR = Path("/data/work")
_EGRESS_HOST = ("1.1.1.1", 443)
_MEMORY_HOG = "bytearray(4 * 1024**3)"
# Four threads hashing a buffer (hashlib releases the GIL) burn about four cores. RLIMIT_CPU counts all
# threads, so with --cpu equal to the timeout the CPU limit fires at about timeout/4 wall seconds, well
# before the wall timeout: the only honest way to see the CPU limit, since one busy thread always
# reaches the wall timeout first.
_CPU_HOG = (
    "import hashlib, threading\n"
    "buf = bytes(16 * 1024**2)\n"
    "def spin():\n"
    "    while True:\n"
    "        hashlib.sha256(buf).digest()\n"
    "for _ in range(4):\n"
    "    threading.Thread(target=spin, daemon=True).start()\n"
    "threading.Event().wait()\n"
)


class CheckFailedError(Exception):
    """A sandbox check failed; the message says why."""


class CheckSkippedError(Exception):
    """A check does not apply to this worker; the message says why."""


def check_user() -> None:
    """The worker runs as the unprivileged user."""
    if sys.platform == "win32":
        raise CheckFailedError("this check runs inside the Linux worker image")
    uid = os.getuid()
    if uid != _UID:
        raise CheckFailedError(f"running as uid {uid}, expected {_UID}")


def check_read_only_root() -> None:
    """The root filesystem, including the code directory, is mounted read-only.

    Writing as a non-root user also fails with EACCES on a writable root, so only EROFS counts, and
    the mount flag is checked too.
    """
    if sys.platform == "win32":
        raise CheckFailedError("this check runs inside the Linux worker image")
    for directory in (Path("/"), Path("/app")):
        if not os.statvfs(directory).f_flag & os.ST_RDONLY:
            raise CheckFailedError(f"{directory} is not mounted read-only")
        probe = directory / "probe"
        try:
            probe.write_text("x")
        except OSError as exc:
            if exc.errno != errno.EROFS:
                raise CheckFailedError(
                    f"writing {probe} failed with {errno.errorcode.get(exc.errno or 0, exc.errno)}, "
                    "expected EROFS"
                ) from exc
            continue
        probe.unlink(missing_ok=True)
        raise CheckFailedError(f"could write {probe}")


def check_writable_dirs() -> None:
    """The tmpfs /tmp and the shared /data/work stay writable."""
    try:
        _WORK_DIR.mkdir(parents=True, exist_ok=True)  # a fresh volume has no work dir yet
        for directory in (Path("/tmp"), _WORK_DIR):  # noqa: S108 - the sandbox's tmpfs
            probe = directory / "sandbox-check-probe"
            probe.write_text("x")
            probe.unlink()
    except OSError as exc:
        raise CheckFailedError(f"cannot write: {exc}") from exc


def check_no_egress() -> None:
    """The container has no route to the internet."""
    try:
        socket.create_connection(_EGRESS_HOST, timeout=3).close()
    except OSError:
        return
    raise CheckFailedError(f"connected to {_EGRESS_HOST[0]}:{_EGRESS_HOST[1]}")


def check_memory_limit() -> None:
    """A tool that allocates past the limit is killed and reported as a memory failure."""
    if core_settings.tool_memory_limit is None:
        raise CheckFailedError("CONVERTLY_TOOL_MEMORY_LIMIT is not set, so no limit applies")
    try:
        run_tool([sys.executable, "-c", _MEMORY_HOG])
    except ConversionFailedError as exc:
        if "memory limit" not in str(exc):
            raise CheckFailedError(f"failed, but not as a memory failure: {exc}") from exc
        return
    raise CheckFailedError("a 4 GiB allocation succeeded")


def check_tool_timeout() -> None:
    """A tool that runs past its timeout is stopped."""
    try:
        run_tool(["sleep", "5"], timeout=1)
    except ToolTimeoutError:
        return
    raise CheckFailedError("sleep 5 was not stopped at a 1 s timeout")


def check_cpu_limit() -> None:
    """A tool that burns more CPU time than its budget is stopped by the CPU limit, not the wall clock."""
    try:
        run_tool([sys.executable, "-c", _CPU_HOG], timeout=6)
    except ToolTimeoutError as exc:
        if "of CPU" not in str(exc):
            raise CheckFailedError(
                f"stopped by the wall timeout, not the CPU limit: {exc}"
            ) from exc
        return
    raise CheckFailedError("a CPU-bound tool was not stopped")


def check_pandoc() -> None:
    """Exercise the runtime and embedded templates under the worker's address space limit."""
    with tempfile.TemporaryDirectory(dir=_WORK_DIR) as folder:
        sample = Path(folder) / "sample.md"
        sample.write_text("# Sandbox check\n", encoding="utf-8")
        document = convert(sample, "docx", out_dir=Path(folder)).output
        result = convert(document, "txt", out_dir=Path(folder)).output
        if "Sandbox check" not in result.read_text(encoding="utf-8"):
            raise CheckFailedError("Pandoc lost the heading during the DOCX round trip")


def check_video() -> None:
    """The slow worker converts 4K video within its limits; the fast one has no ffmpeg."""
    if os.environ.get("WORKER_QUEUE") != "slow":
        raise CheckSkippedError("only the slow worker has ffmpeg")
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise CheckFailedError("ffmpeg is not installed in the slow worker")
    with tempfile.TemporaryDirectory(dir=_WORK_DIR) as folder:
        sample = Path(folder) / "sample.mkv"
        source = ("-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=30", "-t", "2")
        run_tool([ffmpeg, "-v", "error", *source, "-threads", "1", "-c:v", "mpeg4", sample])
        for target in ("mp4", "webm", "gif"):
            try:
                convert(sample, target, out_dir=Path(folder))
            except ConvertlyError as exc:
                raise CheckFailedError(f"4K to {target} failed: {exc}") from exc


CHECKS: tuple[FunctionType, ...] = (
    check_user,
    check_read_only_root,
    check_writable_dirs,
    check_no_egress,
    check_memory_limit,
    check_tool_timeout,
    check_cpu_limit,
    check_pandoc,
    check_video,
)


def main() -> int:
    """Run every check in order; return the exit code."""
    for check in CHECKS:
        name = check.__name__.removeprefix("check_")
        try:
            check()
        except CheckSkippedError as exc:
            print(f"skip {name}: {exc}")
            continue
        except CheckFailedError as exc:
            print(f"FAIL {name}: {exc}")
            return 1
        except Exception as exc:  # noqa: BLE001 - a script's boundary: report any failure as a FAIL line
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
            return 1
        print(f"ok {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
