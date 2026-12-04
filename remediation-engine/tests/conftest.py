"""Shared pytest fixtures for remediation-engine tests."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.config import Settings
from app.guard import CrashLoopGuard
from app.metrics import MetricsRecorder
from app.remediator import RemediationService


class FakeClock:
    """Deterministic controllable clock for CrashLoopGuard tests."""

    def __init__(self, initial: float = 1_700_000_000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


def make_container(
    name: str = "demo-app",
    status: str = "exited",
    labels: dict[str, str] | None = None,
    restarting: bool = False,
    started_at: str | None = None,
) -> MagicMock:
    """Build a mock Docker container object."""
    container = MagicMock()
    container.name = name
    container.id = f"id-{name}"
    container.status = status
    container.labels = labels if labels is not None else {"autoheal.enable": "true"}
    state: dict[str, Any] = {
        "Running": status == "running",
        "Restarting": restarting,
    }
    if started_at is not None:
        state["StartedAt"] = started_at
    else:
        state["StartedAt"] = datetime.now(tz=timezone.utc).isoformat()
    container.attrs = {"State": state}
    return container


def make_webhook_payload(
    alertname: str = "ContainerDown",
    status: str = "firing",
    container_name: str | None = "demo-app",
    remediation: str = "restart",
    severity: str = "critical",
) -> dict[str, Any]:
    """Build a valid Alertmanager v4 webhook dictionary."""
    labels: dict[str, str] = {
        "alertname": alertname,
        "severity": severity,
        "remediation": remediation,
    }
    if container_name is not None:
        labels["name"] = container_name
    return {
        "version": "4",
        "status": status,
        "receiver": "remediation-engine",
        "alerts": [
            {
                "status": status,
                "labels": labels,
                "annotations": {"summary": f"{alertname} on {container_name}"},
            }
        ],
    }


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        dry_run=False,
        max_restarts=3,
        restart_window_seconds=300,
        backoff_base_seconds=15,
        backoff_max_seconds=300,
        quarantine_cooldown_seconds=900,
        stable_reset_seconds=600,
        state_file_path=str(tmp_path / "guard_state.json"),
        prune_until_hours=1,
    )


@pytest.fixture
def metrics() -> MetricsRecorder:
    return MetricsRecorder()


@pytest.fixture
def mock_docker() -> MagicMock:
    client = MagicMock()
    client.ping.return_value = True
    client.containers.prune.return_value = {"ContainersDeleted": [], "SpaceReclaimed": 0}
    client.images.prune.return_value = {"ImagesDeleted": [], "SpaceReclaimed": 0}
    return client


@pytest.fixture
def guard(settings: Settings, clock: FakeClock) -> CrashLoopGuard:
    return CrashLoopGuard(
        max_restarts=settings.max_restarts,
        window_seconds=settings.restart_window_seconds,
        backoff_base_seconds=settings.backoff_base_seconds,
        backoff_max_seconds=settings.backoff_max_seconds,
        quarantine_cooldown_seconds=settings.quarantine_cooldown_seconds,
        stable_reset_seconds=settings.stable_reset_seconds,
        state_file_path=settings.state_file_path,
        time_fn=clock,
    )


@pytest.fixture
def service(
    settings: Settings,
    metrics: MetricsRecorder,
    mock_docker: MagicMock,
    guard: CrashLoopGuard,
) -> RemediationService:
    return RemediationService(
        settings=settings,
        metrics=metrics,
        docker_client=mock_docker,
        guard=guard,
    )
