"""The monitoring config agrees with the code: metric names, and nginx never routing /metrics."""

import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[5]
MONITORING = REPO / "src" / "monitoring"
NGINX = REPO / "src" / "nginx"
SUFFIXES = ("_bucket", "_sum", "_count")


def exposed(client) -> set[str]:
    """Every metric name `/metrics` declares, as its `# HELP` lines spell them."""
    text = client.get("/metrics").text
    return {line.split()[2] for line in text.splitlines() if line.startswith("# HELP ")}


def referenced() -> dict[str, set[str]]:
    files = [
        MONITORING / "prometheus" / "rules.yml",
        *sorted((MONITORING / "grafana" / "dashboards").glob("*.json")),
    ]
    return {
        f.name: set(re.findall(r"\bconvertly_[a-z_]+", f.read_text(encoding="utf-8")))
        for f in files
    }


def test_dashboards_and_rules_use_only_metrics_the_api_exposes(client):
    names = exposed(client)
    for file, used in referenced().items():
        for name in used:
            base = next((name.removesuffix(s) for s in SUFFIXES if name.endswith(s)), name)
            assert name in names or base in names, (
                f"{file} uses {name}, which /metrics does not expose"
            )


def test_dashboards_are_valid_json():
    for dashboard in (MONITORING / "grafana" / "dashboards").glob("*.json"):
        assert json.loads(dashboard.read_text(encoding="utf-8"))["uid"]


def test_nginx_passes_only_api_paths_to_the_api():
    """Every `proxy_pass http://api` sits in a location under /api/, and /metrics is in none."""
    for conf in [*NGINX.rglob("*.conf"), *NGINX.rglob("*.template")]:
        location = None
        for line in conf.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            assert "/metrics" not in stripped, f"{conf.name}: {stripped}"
            if stripped.startswith("location "):
                location = stripped.removeprefix("location ").rstrip("{ ").split()[-1]
            if stripped.startswith("proxy_pass http://api"):
                assert location is not None
                assert location.startswith(("/api/", "^/api/")), f"{conf.name}: {location}"
