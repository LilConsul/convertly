"""A PEP 517 build backend whose wheel holds the pinned Lua tool binaries for this platform.

The tools and their release assets are listed in ``[tool.lua-tools]`` of ``pyproject.toml``.
Each asset is downloaded, checked against its SHA-256, started once to prove it runs here, and
unpacked into the wheel's ``scripts``, which installers put on the environment's PATH.
"""

import base64
import hashlib
import io
import platform
import subprocess
import sysconfig
import tempfile
import tomllib
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

type Settings = dict[str, Any] | None

_PYPROJECT = Path(__file__).with_name("pyproject.toml")


def _config() -> dict:
    return tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))


def _dist(config: dict) -> tuple[str, str]:
    project = config["project"]
    return project["name"].replace("-", "_"), project["version"]


def _metadata(config: dict) -> str:
    project = config["project"]
    return (
        f"Metadata-Version: 2.1\nName: {project['name']}\nVersion: {project['version']}\n"
        f"Summary: {project['description']}\n"
    )


def _tag() -> str:
    return "py3-none-" + sysconfig.get_platform().replace("-", "_").replace(".", "_")


def _check_runs(name: str, data: bytes, url: str, key: str) -> None:
    """Run ``<binary> --version``, so a build for another CPU fails here and not at first use."""
    with tempfile.TemporaryDirectory(prefix="convertly-lua-tools-") as directory:
        binary = Path(directory) / name
        binary.write_bytes(data)
        binary.chmod(0o755)
        try:
            subprocess.run([binary, "--version"], check=True, capture_output=True, timeout=60)  # noqa: S603 - pinned by SHA-256
        except (OSError, subprocess.SubprocessError) as error:
            raise RuntimeError(f"{url}: {name} does not run on {key}: {error}") from error


def _binaries(config: dict) -> dict[str, bytes]:
    """Download every tool's asset for this platform and return its binaries by file name."""
    key = f"{platform.system()}-{platform.machine()}"
    binaries = {}
    for tool, spec in config["tool"]["lua-tools"].items():
        asset = spec["assets"].get(key)
        if asset is None:
            raise RuntimeError(f"No {tool} release for {key}; supported: {sorted(spec['assets'])}")
        url = asset.get("url", spec["url"]) + asset["file"]
        with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 - fixed https URL
            data = response.read()
        digest = hashlib.sha256(data).hexdigest()
        if digest != asset["sha256"]:
            raise RuntimeError(f"{url}: SHA-256 {digest}, expected {asset['sha256']}")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for name in archive.namelist():
                if Path(name).stem == tool:
                    binary = archive.read(name)
                    _check_runs(Path(name).name, binary, url, key)
                    binaries[Path(name).name] = binary
        if not any(Path(name).stem == tool for name in binaries):
            raise RuntimeError(f"{url} holds no {tool} binary")
    return binaries


def _record_line(path: str, data: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    return f"{path},sha256={digest},{len(data)}"


def _write_dist_info(directory: Path, config: dict) -> str:
    name, version = _dist(config)
    dist_info = directory / f"{name}-{version}.dist-info"
    dist_info.mkdir(parents=True, exist_ok=True)
    (dist_info / "METADATA").write_text(_metadata(config), encoding="utf-8")
    return dist_info.name


def get_requires_for_build_wheel(config_settings: Settings = None) -> list[str]:  # noqa: ARG001
    return []


def prepare_metadata_for_build_wheel(
    metadata_directory: str,
    config_settings: Settings = None,  # noqa: ARG001
) -> str:
    return _write_dist_info(Path(metadata_directory), _config())


def build_wheel(
    wheel_directory: str,
    config_settings: Settings = None,  # noqa: ARG001
    metadata_directory: str | None = None,  # noqa: ARG001
) -> str:
    config = _config()
    name, version = _dist(config)
    tag = _tag()
    data_dir = f"{name}-{version}.data/scripts"
    dist_info = f"{name}-{version}.dist-info"
    files = {f"{data_dir}/{file}": blob for file, blob in sorted(_binaries(config).items())}
    files[f"{dist_info}/METADATA"] = _metadata(config).encode()
    files[f"{dist_info}/WHEEL"] = (
        f"Wheel-Version: 1.0\nGenerator: convertly-lua-tools\nRoot-Is-Purelib: false\nTag: {tag}\n"
    ).encode()
    record = [_record_line(path, data) for path, data in files.items()]
    files[f"{dist_info}/RECORD"] = ("\n".join([*record, f"{dist_info}/RECORD,,"]) + "\n").encode()

    filename = f"{name}-{version}-{tag}.whl"
    Path(wheel_directory).mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(Path(wheel_directory) / filename, "w", zipfile.ZIP_DEFLATED) as wheel:
        for path, data in files.items():
            info = zipfile.ZipInfo(path, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if path.startswith(data_dir) else 0o644) << 16
            wheel.writestr(info, data)
    return filename
