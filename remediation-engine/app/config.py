"""Configuration and structured JSON logging for the Auto-Remediation Engine."""

from __future__ import annotations

import json
import logging
import secrets
import sys
from datetime import datetime, timezone
from typing import Any

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-driven settings for the remediation engine."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_version: str = Field(default="2.0.0", description="Application release version")
    log_level: str = Field(
        default="INFO",
        description="Logging level (DEBUG, INFO, WARNING, ERROR)",
    )
    dry_run: bool = Field(default=False, description="If true, log actions without mutating Docker")
    autoheal_label: str = Field(default="autoheal.enable", description="Opt-in container label key")
    protected_containers: tuple[str, ...] = (
        "cadvisor",
        "prometheus",
        "alertmanager",
        "grafana",
        "remediation-engine",
        "portal",
    )
    protected_services: tuple[str, ...] = (
        "cadvisor",
        "prometheus",
        "alertmanager",
        "grafana",
        "remediation-engine",
        "portal",
    )
    history_limit: int = Field(default=200, ge=10, le=5000)

    # CrashLoop guard settings
    max_restarts: int = Field(default=3, ge=1, le=50)
    restart_window_seconds: int = Field(default=300, ge=10)
    backoff_base_seconds: int = Field(default=15, ge=1)
    backoff_max_seconds: int = Field(default=300, ge=1)
    quarantine_cooldown_seconds: int = Field(default=900, ge=10)
    stable_reset_seconds: int = Field(default=600, ge=10)
    state_file_path: str = Field(default="/data/guard_state.json")

    # Pruning settings
    prune_until_hours: int = Field(default=1, ge=0)

    # Portal authentication & session settings
    portal_admin_user: str = Field(default="admin")
    portal_admin_password: str = Field(default="ChangeMe-Portal-Admin-2026!")
    portal_session_secret: str = Field(default="")
    portal_session_ttl_seconds: int = Field(default=43200, ge=60)
    portal_cookie_secure: bool = Field(default=False)
    login_rate_limit_attempts: int = Field(default=5, ge=1, le=100)
    login_rate_limit_window_seconds: int = Field(default=60, ge=5, le=3600)

    # Optional shared secret for Alertmanager webhook (internal network only by default)
    webhook_shared_secret: str = Field(default="")

    # Internal Docker network URLs for observability queries
    prometheus_base_url: str = Field(default="http://prometheus:9090/prometheus")
    alertmanager_base_url: str = Field(default="http://alertmanager:9093/alertmanager")
    cadvisor_base_url: str = Field(default="http://cadvisor:8080")
    grafana_base_url: str = Field(default="http://grafana:3000/grafana")
    portal_base_url: str = Field(default="http://portal")

    @model_validator(mode="after")
    def _ensure_session_secret(self) -> Settings:
        if not self.portal_session_secret.strip():
            self.portal_session_secret = secrets.token_urlsafe(32)
        return self


class JsonLogFormatter(logging.Formatter):
    """Formats log records as single-line structured JSON objects."""

    _RESERVED = {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in self._RESERVED and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logging with structured JSON output."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())
    root.handlers.clear()
    root.addHandler(handler)
