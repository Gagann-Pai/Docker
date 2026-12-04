"""Pydantic schemas for Alertmanager webhooks and engine API responses."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


class AlertItem(BaseModel):
    """Represents a single alert entry in an Alertmanager webhook payload."""

    status: Literal["firing", "resolved"]
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    startsAt: str | None = None
    endsAt: str | None = None
    generatorURL: str | None = None
    fingerprint: str | None = None

    def extract_container_name(self) -> str | None:
        """Return normalized container name from alert labels if present."""
        for key in ("name", "container_name", "container"):
            raw = self.labels.get(key)
            if raw:
                return raw.strip().lstrip("/")
        return None


class AlertmanagerWebhook(BaseModel):
    """Top-level Alertmanager v4 webhook payload."""

    version: str = "4"
    groupKey: str = ""
    truncatedAlerts: int = 0
    status: Literal["firing", "resolved"]
    receiver: str = ""
    groupLabels: dict[str, str] = Field(default_factory=dict)
    commonLabels: dict[str, str] = Field(default_factory=dict)
    commonAnnotations: dict[str, str] = Field(default_factory=dict)
    externalURL: str = ""
    alerts: list[AlertItem] = Field(default_factory=list)


class ActionOutcome(BaseModel):
    """Outcome for an individual alert processed by the remediation engine."""

    correlation_id: str
    alertname: str
    status: str
    container: str | None
    action: str
    result: str
    detail: str = ""
    dry_run: bool = False
    timestamp: datetime = Field(default_factory=lambda: datetime.now(tz=timezone.utc))


class WebhookResponse(BaseModel):
    """Response returned by POST /webhook."""

    correlation_id: str
    processed: int
    outcomes: list[ActionOutcome]


class HealthResponse(BaseModel):
    """Response returned by GET /health."""

    status: Literal["healthy", "degraded"]
    docker_connected: bool
    dry_run: bool
    uptime_seconds: float
    details: dict[str, Any] = Field(default_factory=dict)

