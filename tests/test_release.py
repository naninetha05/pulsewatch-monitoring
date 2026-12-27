"""Keep the review version, chart and deployment examples aligned."""

from pathlib import Path

import yaml

from app.main import app
from app.worker import VERSION


def test_release_metadata():
    chart = yaml.safe_load(Path("charts/pulsewatch/Chart.yaml").read_text())
    assert chart["appVersion"] == chart["version"] == app.version == VERSION
    assert "v" + VERSION in Path("charts/pulsewatch/values.yaml").read_text()
    assert "v" + VERSION in Path("deploy/compose.yaml").read_text()
    assert "## " + VERSION in Path("CHANGELOG.md").read_text(encoding="utf8")
    for file in ("ci", "security"):
        workflow = Path(f".github/workflows/{file}.yml").read_text(encoding="utf8")
        assert 'branches: [main, "release/**"]' in workflow


def test_compose_settings():
    from app.config import Settings

    for file in ["docker-compose.yml", "deploy/compose.yaml"]:
        services = yaml.safe_load(Path(file).read_text(encoding="utf8"))["services"]
        api = services["api"]["environment"]
        worker = services["worker"]["environment"]
        for field in Settings.model_fields:
            key = "PULSEWATCH_" + field.upper()
            assert key in api or key in worker, key
        assert not any(
            key in worker for key in ["PULSEWATCH_API_KEY", "PULSEWATCH_AI_TOKEN", "PULSEWATCH_METRICS_TOKEN"]
        )
        for field in ["RETENTION_DAYS", "CONFIRMATIONS", "ALERT_LATENCY_MS", "RECOVERY_CONFIRMATIONS"]:
            assert api["PULSEWATCH_" + field] == worker["PULSEWATCH_" + field]
