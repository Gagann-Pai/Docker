"""Unit tests for ObservabilityClient internal HTTP queries."""

from __future__ import annotations

import httpx

from app.clients import ObservabilityClient


def _mock_transport(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_observability_client_queries_and_health_checks() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/prometheus/api/v1/query":
            return httpx.Response(200, json={"status": "success", "data": {"result": [{"x": 1}]}})
        if path == "/prometheus/api/v1/query_range":
            return httpx.Response(200, json={"status": "success", "data": {"result": [{"y": 2}]}})
        if path == "/prometheus/api/v1/targets":
            return httpx.Response(
                200,
                json={"status": "success", "data": {"activeTargets": [{"health": "up"}]}},
            )
        if path == "/alertmanager/api/v2/alerts":
            return httpx.Response(200, json=[{"labels": {"alertname": "ContainerDown"}}])
        if path.endswith("/healthz") or path.endswith("/-/healthy") or path.endswith("/api/health"):
            return httpx.Response(200, text="ok")
        return httpx.Response(500, text="fail")

    client = ObservabilityClient(
        prometheus_base_url="http://prometheus:9090/prometheus",
        alertmanager_base_url="http://alertmanager:9093/alertmanager",
        cadvisor_base_url="http://cadvisor:8080",
        grafana_base_url="http://grafana:3000/grafana",
        portal_base_url="http://portal",
        http_client=_mock_transport(handler),
    )

    assert client.query_prometheus("up") == [{"x": 1}]
    assert client.query_prometheus_range("up") == [{"y": 2}]
    assert client.get_prometheus_targets() == [{"health": "up"}]
    assert len(client.get_alertmanager_alerts()) == 1

    health = client.check_all_services(engine_healthy=True)
    assert len(health) == 6
    assert all(item["healthy"] is True for item in health)


def test_observability_client_handles_http_errors_gracefully() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = ObservabilityClient(
        prometheus_base_url="http://prometheus:9090/prometheus",
        alertmanager_base_url="http://alertmanager:9093/alertmanager",
        cadvisor_base_url="http://cadvisor:8080",
        grafana_base_url="http://grafana:3000/grafana",
        portal_base_url="http://portal",
        http_client=_mock_transport(handler),
    )

    assert client.query_prometheus("up") == []
    assert client.query_prometheus_range("up") == []
    assert client.get_prometheus_targets() == []
    assert client.get_alertmanager_alerts() == []
    health = client.check_all_services(engine_healthy=False)
    assert all(item["healthy"] is False for item in health)
