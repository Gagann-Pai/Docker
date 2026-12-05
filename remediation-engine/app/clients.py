"""Internal HTTP client for querying Prometheus, Alertmanager, and service health."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class ObservabilityClient:
    """Queries Prometheus, Alertmanager, cAdvisor, Grafana, and Portal over Docker network."""

    def __init__(
        self,
        prometheus_base_url: str,
        alertmanager_base_url: str,
        cadvisor_base_url: str,
        grafana_base_url: str,
        portal_base_url: str,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.prometheus_base_url = prometheus_base_url.rstrip("/")
        self.alertmanager_base_url = alertmanager_base_url.rstrip("/")
        self.cadvisor_base_url = cadvisor_base_url.rstrip("/")
        self.grafana_base_url = grafana_base_url.rstrip("/")
        self.portal_base_url = portal_base_url.rstrip("/")
        self._client = http_client

    def _get_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=5.0)
        return self._client

    def query_prometheus(self, promql: str) -> list[dict[str, Any]]:
        """Execute an instant PromQL query and return result items."""
        url = f"{self.prometheus_base_url}/api/v1/query"
        try:
            resp = self._get_client().get(url, params={"query": promql})
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("status") != "success":
                return []
            return list(payload.get("data", {}).get("result", []))
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Prometheus instant query failed", extra={"error": str(exc)})
            return []

    def query_prometheus_range(
        self,
        promql: str,
        minutes: int = 30,
        step: str = "30s",
    ) -> list[dict[str, Any]]:
        """Execute a PromQL range query over the last ``minutes`` minutes."""
        end = time.time()
        start = end - (minutes * 60)
        url = f"{self.prometheus_base_url}/api/v1/query_range"
        try:
            resp = self._get_client().get(
                url,
                params={
                    "query": promql,
                    "start": f"{start:.0f}",
                    "end": f"{end:.0f}",
                    "step": step,
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("status") != "success":
                return []
            return list(payload.get("data", {}).get("result", []))
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Prometheus range query failed", extra={"error": str(exc)})
            return []

    def get_prometheus_targets(self) -> list[dict[str, Any]]:
        """Fetch active scrape targets from Prometheus."""
        url = f"{self.prometheus_base_url}/api/v1/targets"
        try:
            resp = self._get_client().get(url)
            resp.raise_for_status()
            payload = resp.json()
            return list(payload.get("data", {}).get("activeTargets", []))
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Failed to fetch Prometheus targets", extra={"error": str(exc)})
            return []

    def get_alertmanager_alerts(self) -> list[dict[str, Any]]:
        """Fetch current alerts from Alertmanager v2 API."""
        url = f"{self.alertmanager_base_url}/api/v2/alerts"
        try:
            resp = self._get_client().get(url)
            resp.raise_for_status()
            data = resp.json()
            return list(data) if isinstance(data, list) else []
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Failed to fetch Alertmanager alerts", extra={"error": str(exc)})
            return []

    def check_health_endpoint(self, name: str, url: str) -> dict[str, Any]:
        """Probe a single internal HTTP health endpoint."""
        try:
            resp = self._get_client().get(url, timeout=3.0)
            healthy = 200 <= resp.status_code < 400
            return {
                "service": name,
                "healthy": healthy,
                "status_code": resp.status_code,
                "detail": "OK" if healthy else f"HTTP {resp.status_code}",
            }
        except httpx.HTTPError as exc:
            return {
                "service": name,
                "healthy": False,
                "status_code": None,
                "detail": str(exc),
            }

    def check_all_services(self, engine_healthy: bool) -> list[dict[str, Any]]:
        """Aggregate health across all core services in the stack."""
        checks = [
            ("portal", f"{self.portal_base_url}/healthz"),
            ("cadvisor", f"{self.cadvisor_base_url}/healthz"),
            ("prometheus", f"{self.prometheus_base_url}/-/healthy"),
            ("alertmanager", f"{self.alertmanager_base_url}/-/healthy"),
            ("grafana", f"{self.grafana_base_url}/api/health"),
        ]
        results = [
            {
                "service": "remediation-engine",
                "healthy": engine_healthy,
                "status_code": 200 if engine_healthy else 503,
                "detail": "OK" if engine_healthy else "Docker socket disconnected",
            }
        ]
        for name, url in checks:
            results.append(self.check_health_endpoint(name, url))
        return results
