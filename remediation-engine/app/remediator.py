"""Core Docker remediation logic and safety guardrails."""

from __future__ import annotations

import logging
import threading
from collections import deque
from typing import Any

import docker
from docker.errors import APIError, DockerException, NotFound

from app.config import Settings
from app.metrics import MetricsRecorder
from app.models import ActionOutcome, AlertItem, AlertmanagerWebhook, WebhookResponse

logger = logging.getLogger(__name__)


class RemediationService:
    """Processes Alertmanager alerts and executes guarded Docker actions."""

    def __init__(
        self,
        settings: Settings,
        metrics: MetricsRecorder,
        docker_client: docker.DockerClient | None = None,
    ) -> None:
        self.settings = settings
        self.metrics = metrics
        self._docker_client = docker_client
        self._lock = threading.Lock()
        self._history: deque[ActionOutcome] = deque(maxlen=settings.history_limit)

    def get_docker_client(self) -> docker.DockerClient:
        """Return an active Docker client, connecting lazily if needed."""
        if self._docker_client is None:
            self._docker_client = docker.from_env()
        return self._docker_client

    def ping_docker(self) -> bool:
        """Return True if the Docker daemon responds to ping."""
        try:
            return bool(self.get_docker_client().ping())
        except DockerException as exc:
            logger.warning("Docker ping failed", extra={"error": str(exc)})
            return False

    def is_protected(self, container_name: str, container: Any | None = None) -> bool:
        """Return True if the container belongs to the protected monitoring stack."""
        normalized = container_name.strip().lstrip("/").lower()
        protected_names = {name.lower() for name in self.settings.protected_containers}
        if normalized in protected_names:
            return True

        if container is not None:
            labels: dict[str, str] = getattr(container, "labels", None) or {}
            service_name = labels.get("com.docker.compose.service", "").lower()
            if service_name in {svc.lower() for svc in self.settings.protected_services}:
                return True
            if labels.get("autoheal.protected", "").lower() == "true":
                return True

        return False

    def is_opted_in(self, container: Any) -> bool:
        """Return True only when the container carries the opt-in autoheal label."""
        labels: dict[str, str] = getattr(container, "labels", None) or {}
        return labels.get(self.settings.autoheal_label, "").lower() == "true"

    def get_history(self, limit: int = 50) -> list[ActionOutcome]:
        """Return recent remediation outcomes ordered newest-first."""
        with self._lock:
            items = list(self._history)
        items.reverse()
        return items[: max(1, limit)]

    def _record_outcome(self, outcome: ActionOutcome) -> ActionOutcome:
        with self._lock:
            self._history.append(outcome)
        self.metrics.record_attempt(
            container=outcome.container or "unknown",
            action=outcome.action,
            result=outcome.result,
        )
        return outcome

    def handle_webhook(self, payload: AlertmanagerWebhook, correlation_id: str) -> WebhookResponse:
        """Process all alerts in an Alertmanager webhook payload."""
        outcomes: list[ActionOutcome] = []
        for alert in payload.alerts:
            outcome = self._process_alert(alert, correlation_id)
            outcomes.append(self._record_outcome(outcome))
        return WebhookResponse(
            correlation_id=correlation_id,
            processed=len(outcomes),
            outcomes=outcomes,
        )

    def _process_alert(self, alert: AlertItem, correlation_id: str) -> ActionOutcome:
        alertname = alert.labels.get("alertname", "unknown")
        severity = alert.labels.get("severity", "unknown")
        requested_action = alert.labels.get("remediation", "restart")
        container_name = alert.extract_container_name()

        self.metrics.record_alert(
            alertname=alertname,
            status=alert.status,
            severity=severity,
            container=container_name or "unknown",
        )

        log_ctx = {
            "correlation_id": correlation_id,
            "alertname": alertname,
            "alert_status": alert.status,
            "container": container_name,
            "requested_action": requested_action,
            "dry_run": self.settings.dry_run,
        }

        if alert.status == "resolved":
            logger.info("Alert resolved; no remediation action needed", extra=log_ctx)
            return ActionOutcome(
                correlation_id=correlation_id,
                alertname=alertname,
                status=alert.status,
                container=container_name,
                action="none",
                result="resolved",
                detail="Alert transitioned to resolved state",
                dry_run=self.settings.dry_run,
            )

        if requested_action == "none":
            logger.info("Alert specifies remediation=none; skipping", extra=log_ctx)
            return ActionOutcome(
                correlation_id=correlation_id,
                alertname=alertname,
                status=alert.status,
                container=container_name,
                action="none",
                result="skipped_no_action",
                detail="Alert label remediation=none",
                dry_run=self.settings.dry_run,
            )

        if not container_name:
            logger.warning("Alert missing container name label; skipping", extra=log_ctx)
            return ActionOutcome(
                correlation_id=correlation_id,
                alertname=alertname,
                status=alert.status,
                container=None,
                action=requested_action,
                result="skipped_no_container",
                detail="No container name label present in alert",
                dry_run=self.settings.dry_run,
            )

        if self.is_protected(container_name):
            logger.warning("Refusing action on protected monitoring container", extra=log_ctx)
            return ActionOutcome(
                correlation_id=correlation_id,
                alertname=alertname,
                status=alert.status,
                container=container_name,
                action=requested_action,
                result="blocked_protected",
                detail="Container belongs to the protected monitoring stack",
                dry_run=self.settings.dry_run,
            )

        return self._execute_container_action(
            alertname=alertname,
            alert_status=alert.status,
            container_name=container_name,
            requested_action=requested_action,
            correlation_id=correlation_id,
            log_ctx=log_ctx,
        )

    def _execute_container_action(
        self,
        alertname: str,
        alert_status: str,
        container_name: str,
        requested_action: str,
        correlation_id: str,
        log_ctx: dict[str, Any],
    ) -> ActionOutcome:
        try:
            client = self.get_docker_client()
            container = client.containers.get(container_name)
        except NotFound:
            logger.warning("Target container not found", extra=log_ctx)
            return ActionOutcome(
                correlation_id=correlation_id,
                alertname=alertname,
                status=alert_status,
                container=container_name,
                action=requested_action,
                result="container_not_found",
                detail=f"Container '{container_name}' does not exist",
                dry_run=self.settings.dry_run,
            )
        except DockerException as exc:
            logger.error("Docker API error while inspecting container", extra={**log_ctx, "error": str(exc)})
            return ActionOutcome(
                correlation_id=correlation_id,
                alertname=alertname,
                status=alert_status,
                container=container_name,
                action=requested_action,
                result="docker_error",
                detail=str(exc),
                dry_run=self.settings.dry_run,
            )

        if self.is_protected(container_name, container):
            logger.warning("Refusing action on protected container via labels", extra=log_ctx)
            return ActionOutcome(
                correlation_id=correlation_id,
                alertname=alertname,
                status=alert_status,
                container=container_name,
                action=requested_action,
                result="blocked_protected",
                detail="Container is protected by compose service or autoheal.protected label",
                dry_run=self.settings.dry_run,
            )

        if not self.is_opted_in(container):
            logger.info("Container not opted in for auto-remediation; skipping", extra=log_ctx)
            return ActionOutcome(
                correlation_id=correlation_id,
                alertname=alertname,
                status=alert_status,
                container=container_name,
                action=requested_action,
                result="skipped_not_opted_in",
                detail=f"Missing {self.settings.autoheal_label}=true label",
                dry_run=self.settings.dry_run,
            )

        attrs: dict[str, Any] = getattr(container, "attrs", None) or {}
        state: dict[str, Any] = attrs.get("State", {})
        if getattr(container, "status", "") == "restarting" or state.get("Restarting") is True:
            logger.info("Container is already restarting; skipping", extra=log_ctx)
            return ActionOutcome(
                correlation_id=correlation_id,
                alertname=alertname,
                status=alert_status,
                container=container_name,
                action=requested_action,
                result="already_restarting",
                detail="Container is already in restarting state",
                dry_run=self.settings.dry_run,
            )

        if self.settings.dry_run:
            logger.info("DRY_RUN enabled: would restart container", extra=log_ctx)
            return ActionOutcome(
                correlation_id=correlation_id,
                alertname=alertname,
                status=alert_status,
                container=container_name,
                action="restart",
                result="dry_run",
                detail=f"Would restart container '{container_name}'",
                dry_run=True,
            )

        try:
            container.restart(timeout=10)
        except APIError as exc:
            logger.error("Failed to restart container", extra={**log_ctx, "error": str(exc)})
            return ActionOutcome(
                correlation_id=correlation_id,
                alertname=alertname,
                status=alert_status,
                container=container_name,
                action="restart",
                result="failed",
                detail=str(exc),
                dry_run=False,
            )

        logger.info("Successfully restarted container", extra=log_ctx)
        return ActionOutcome(
            correlation_id=correlation_id,
            alertname=alertname,
            status=alert_status,
            container=container_name,
            action="restart",
            result="success",
            detail=f"Restarted container '{container_name}'",
            dry_run=False,
        )

