"""Configuration and structured JSON logging for the Auto-Remediation Engine."""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-driven settings for the remediation engine."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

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
    )
    protected_services: tuple[str, ...] = (
        "cadvisor",
        "prometheus",
        "alertmanager",
        "grafana",
        "remediation-engine",
    )
    history_limit: int = Field(default=200, ge=10, le=5000)

    # CrashLoop guard settings (used in feature/05-crashloop-guard)
    max_restarts: int = Field(default=3, ge=1, le=50)
    restart_window_seconds: int = Field(default=300, ge=10)
    backoff_base_seconds: int = Field(default=15, ge=1)
    backoff_max_seconds: int = Field(default=300, ge=1)
    quarantine_cooldown_seconds: int = Field(default=900, ge=10)
    stable_reset_seconds: int = Field(default=600, ge=10)
    state_file_path: str = Field(default="/data/guard_state.json")

    # Pruning settings (used in feature/06-log-and-resource-pruning)
    prune_until_hours: int = Field(default=1, ge=0)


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
