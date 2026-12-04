"""Tests for Pydantic models and webhook label extraction."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.models import AlertItem, AlertmanagerWebhook


def test_extract_container_name_priority_and_normalization() -> None:
    item1 = AlertItem(status="firing", labels={"name": "/demo-nginx"})
    assert item1.extract_container_name() == "demo-nginx"

    item2 = AlertItem(status="firing", labels={"container_name": " /api "})
    assert item2.extract_container_name() == "api"

    item3 = AlertItem(status="firing", labels={"container": "worker"})
    assert item3.extract_container_name() == "worker"

    item4 = AlertItem(status="firing", labels={"alertname": "NodeDown"})
    assert item4.extract_container_name() is None


def test_webhook_validation_rejects_invalid_status() -> None:
    with pytest.raises(ValidationError):
        AlertmanagerWebhook(status="invalid-state", alerts=[])  # type: ignore[arg-type]
