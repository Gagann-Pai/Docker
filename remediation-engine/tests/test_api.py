"""FastAPI endpoint tests using TestClient."""

from __future__ import annotations

from unittest.mock import MagicMock

from docker.errors import DockerException
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.metrics import MetricsRecorder
from app.remediator import RemediationService
from tests.conftest import make_container, make_webhook_payload


def test_health_and_degraded_states(
    settings: Settings,
    metrics: MetricsRecorder,
    mock_docker: MagicMock,
) -> None:
    svc = RemediationService(settings=settings, metrics=metrics, docker_client=mock_docker)
    client = TestClient(create_app(settings=settings, service=svc, metrics=metrics))

    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "healthy"
    assert resp.json()["docker_connected"] is True

    mock_docker.ping.side_effect = DockerException("socket unavailable")
    degraded = client.get("/health")
    assert degraded.status_code == 200
    assert degraded.json()["status"] == "degraded"
    assert degraded.json()["docker_connected"] is False


def test_webhook_history_metrics_quarantine_and_prune_endpoints(
    settings: Settings,
    metrics: MetricsRecorder,
    mock_docker: MagicMock,
    service: RemediationService,
) -> None:
    target = make_container(name="demo-nginx", status="exited")
    mock_docker.containers.get.return_value = target
    client = TestClient(create_app(settings=settings, service=service, metrics=metrics))

    # Malformed payload -> 422
    bad = client.post("/webhook", json={"invalid": "payload"})
    assert bad.status_code == 422

    # Valid webhook -> 200 and restarts target
    ok = client.post("/webhook", json=make_webhook_payload(container_name="demo-nginx"))
    assert ok.status_code == 200
    body = ok.json()
    assert body["processed"] == 1
    assert body["outcomes"][0]["result"] == "success"

    # History contains the action
    hist = client.get("/history?limit=10")
    assert hist.status_code == 200
    assert len(hist.json()) == 1
    assert hist.json()[0]["container"] == "demo-nginx"

    # Metrics endpoint exposes required Prometheus metrics
    metrics_resp = client.get("/metrics")
    assert metrics_resp.status_code == 200
    text = metrics_resp.text
    assert "remediation_attempts_total" in text
    assert "remediation_quarantined_containers" in text
    assert "remediation_last_action_timestamp" in text

    # Quarantine & reset endpoints
    q_resp = client.get("/quarantine")
    assert q_resp.status_code == 200
    assert "demo-nginx" in q_resp.json()["containers"]

    reset_resp = client.post("/quarantine/demo-nginx/reset")
    assert reset_resp.status_code == 200
    assert reset_resp.json()["reset"] is True

    # Prune endpoint
    prune_resp = client.post("/prune?dry_run=true")
    assert prune_resp.status_code == 200
    assert prune_resp.json()["dry_run"] is True
