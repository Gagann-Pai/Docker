"""Prometheus metrics exposed by the Auto-Remediation Engine."""

from __future__ import annotations

import time

from prometheus_client import CollectorRegistry, Counter, Gauge, generate_latest


class MetricsRecorder:
    """Encapsulates Prometheus metrics with an isolated registry for testability."""

    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry()
        self.alerts_received_total = Counter(
            "remediation_alerts_received_total",
            "Total alerts received from Alertmanager",
            labelnames=("alertname", "status", "severity"),
            registry=self.registry,
        )
        self.attempts_total = Counter(
            "remediation_attempts_total",
            "Total remediation attempts executed or evaluated",
            labelnames=("container", "action", "result"),
            registry=self.registry,
        )
        self.quarantined_containers = Gauge(
            "remediation_quarantined_containers",
            "Current number of quarantined containers",
            registry=self.registry,
        )
        self.last_action_timestamp = Gauge(
            "remediation_last_action_timestamp",
            "Unix timestamp of the most recent remediation attempt",
            labelnames=("container", "action"),
            registry=self.registry,
        )
        self.active_alerts = Gauge(
            "remediation_active_alerts",
            "Currently firing alerts tracked by the remediation engine (1=firing, 0=resolved)",
            labelnames=("alertname", "container", "severity"),
            registry=self.registry,
        )

    def record_alert(self, alertname: str, status: str, severity: str, container: str) -> None:
        """Increment alert counter and update active alert gauge."""
        self.alerts_received_total.labels(
            alertname=alertname,
            status=status,
            severity=severity,
        ).inc()
        self.active_alerts.labels(
            alertname=alertname,
            container=container,
            severity=severity,
        ).set(1.0 if status == "firing" else 0.0)

    def record_attempt(self, container: str, action: str, result: str) -> None:
        """Increment remediation attempt counter and update last action timestamp."""
        self.attempts_total.labels(
            container=container,
            action=action,
            result=result,
        ).inc()
        self.last_action_timestamp.labels(
            container=container,
            action=action,
        ).set(time.time())

    def set_quarantined_count(self, count: int) -> None:
        """Update the quarantined container gauge."""
        self.quarantined_containers.set(float(count))

    def render(self) -> bytes:
        """Render all metrics in Prometheus text exposition format."""
        return generate_latest(self.registry)

