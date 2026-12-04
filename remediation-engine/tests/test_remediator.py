"""Tests for RemediationService safety rules, error handling, and actions."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from docker.errors import APIError, NotFound

from app.config import Settings
from app.guard import CrashLoopGuard
from app.metrics import MetricsRecorder
from app.models import AlertmanagerWebhook
from app.remediator import RemediationService
from tests.conftest import FakeClock, make_container, make_webhook_payload


@pytest.mark.parametrize(
    "protected_name",
    ["cadvisor", "prometheus", "alertmanager", "grafana", "remediation-engine"],
)
def test_never_touches_monitoring_stack_by_name(
    service: RemediationService,
    mock_docker: MagicMock,
    protected_name: str,
) -> None:
    payload = AlertmanagerWebhook(**make_webhook_payload(container_name=protected_name))
    res = service.handle_webhook(payload, correlation_id="corr-1")

    assert res.outcomes[0].result == "blocked_protected"
    mock_docker.containers.get.assert_not_called()


def test_never_touches_mislabeled_protected_service(
    service: RemediationService,
    mock_docker: MagicMock,
) -> None:
    mislabeled = make_container(
        name="custom-prom-name",
        labels={
            "autoheal.enable": "true",
            "com.docker.compose.service": "prometheus",
        },
    )
    mock_docker.containers.get.return_value = mislabeled

    payload = AlertmanagerWebhook(**make_webhook_payload(container_name="custom-prom-name"))
    res = service.handle_webhook(payload, correlation_id="corr-2")

    assert res.outcomes[0].result == "blocked_protected"
    mislabeled.restart.assert_not_called()


def test_opt_in_label_required(
    service: RemediationService,
    mock_docker: MagicMock,
) -> None:
    unlabeled = make_container(name="plain-app", labels={})
    mock_docker.containers.get.return_value = unlabeled

    payload = AlertmanagerWebhook(**make_webhook_payload(container_name="plain-app"))
    res = service.handle_webhook(payload, correlation_id="corr-3")

    assert res.outcomes[0].result == "skipped_not_opted_in"
    unlabeled.restart.assert_not_called()


def test_dry_run_mode_logs_without_mutating(
    settings: Settings,
    metrics: MetricsRecorder,
    mock_docker: MagicMock,
    guard: CrashLoopGuard,
) -> None:
    dry_settings = settings.model_copy(update={"dry_run": True})
    svc = RemediationService(
        settings=dry_settings,
        metrics=metrics,
        docker_client=mock_docker,
        guard=guard,
    )
    target = make_container(name="demo-nginx")
    mock_docker.containers.get.return_value = target

    payload = AlertmanagerWebhook(**make_webhook_payload(container_name="demo-nginx"))
    res = svc.handle_webhook(payload, correlation_id="corr-dry")

    assert res.outcomes[0].result == "dry_run"
    assert res.outcomes[0].dry_run is True
    target.restart.assert_not_called()


def test_handles_not_found_already_restarting_and_api_errors(
    service: RemediationService,
    mock_docker: MagicMock,
) -> None:
    # NotFound
    mock_docker.containers.get.side_effect = NotFound("gone")
    res_nf = service.handle_webhook(
        AlertmanagerWebhook(**make_webhook_payload(container_name="missing")),
        correlation_id="corr-nf",
    )
    assert res_nf.outcomes[0].result == "container_not_found"

    # Already restarting
    restarting = make_container(name="busy", status="restarting", restarting=True)
    mock_docker.containers.get.side_effect = None
    mock_docker.containers.get.return_value = restarting
    res_busy = service.handle_webhook(
        AlertmanagerWebhook(**make_webhook_payload(container_name="busy")),
        correlation_id="corr-busy",
    )
    assert res_busy.outcomes[0].result == "already_restarting"
    restarting.restart.assert_not_called()

    # Docker APIError on restart
    broken = make_container(name="broken", status="exited")
    broken.restart.side_effect = APIError("daemon error")
    mock_docker.containers.get.return_value = broken
    res_err = service.handle_webhook(
        AlertmanagerWebhook(**make_webhook_payload(container_name="broken")),
        correlation_id="corr-err",
    )
    assert res_err.outcomes[0].result == "failed"


def test_resolved_and_none_and_missing_container_label(
    service: RemediationService,
    mock_docker: MagicMock,
) -> None:
    res_resolved = service.handle_webhook(
        AlertmanagerWebhook(**make_webhook_payload(status="resolved", container_name="demo")),
        correlation_id="corr-res",
    )
    assert res_resolved.outcomes[0].result == "resolved"

    res_none = service.handle_webhook(
        AlertmanagerWebhook(**make_webhook_payload(remediation="none", container_name="demo")),
        correlation_id="corr-none",
    )
    assert res_none.outcomes[0].result == "skipped_no_action"

    res_missing_lbl = service.handle_webhook(
        AlertmanagerWebhook(**make_webhook_payload(container_name=None)),
        correlation_id="corr-nolbl",
    )
    assert res_missing_lbl.outcomes[0].result == "skipped_no_container"
    mock_docker.containers.get.assert_not_called()


def test_prune_logs_action_executes_pruner(
    service: RemediationService,
    mock_docker: MagicMock,
) -> None:
    spammer = make_container(name="demo-log-spammer", status="running")
    mock_docker.containers.get.return_value = spammer
    mock_docker.containers.prune.return_value = {
        "ContainersDeleted": ["old-1"],
        "SpaceReclaimed": 1024,
    }
    mock_docker.images.prune.return_value = {"ImagesDeleted": [], "SpaceReclaimed": 0}

    payload = AlertmanagerWebhook(
        **make_webhook_payload(
            alertname="HighDiskIO",
            container_name="demo-log-spammer",
            remediation="prune_logs",
            severity="warning",
        )
    )
    res = service.handle_webhook(payload, correlation_id="corr-prune")
    assert res.outcomes[0].action == "prune_logs"
    assert res.outcomes[0].result == "success"
    spammer.restart.assert_not_called()


def test_crashloop_guard_blocks_after_max_restarts(
    service: RemediationService,
    mock_docker: MagicMock,
    clock: FakeClock,
) -> None:
    target = make_container(name="demo-crashloop", status="exited")
    mock_docker.containers.get.return_value = target

    for i, wait_sec in enumerate((0, 16, 31)):
        clock.advance(wait_sec)
        res = service.handle_webhook(
            AlertmanagerWebhook(**make_webhook_payload(container_name="demo-crashloop")),
            correlation_id=f"c-{i}",
        )
        assert res.outcomes[0].result == "success"

    clock.advance(61)
    quarantined_res = service.handle_webhook(
        AlertmanagerWebhook(**make_webhook_payload(container_name="demo-crashloop")),
        correlation_id="c-q",
    )
    assert quarantined_res.outcomes[0].result == "quarantined"
    assert target.restart.call_count == 3
