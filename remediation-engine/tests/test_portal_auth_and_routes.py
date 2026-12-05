"""Tests for portal authentication, /api routes, chaos restrictions, and webhook secret."""

from __future__ import annotations

from unittest.mock import MagicMock

from docker.errors import NotFound
from fastapi.testclient import TestClient

from app.auth import SESSION_COOKIE_NAME, AuthManager
from app.chaos import ChaosManager
from app.clients import ObservabilityClient
from app.config import Settings
from app.main import create_app
from app.metrics import MetricsRecorder
from app.models import AlertmanagerWebhook
from app.remediator import RemediationService
from tests.conftest import FakeClock, make_container, make_webhook_payload


def _build_mock_obs() -> MagicMock:
    obs = MagicMock(spec=ObservabilityClient)
    obs.get_alertmanager_alerts.return_value = [
        {
            "labels": {
                "alertname": "ContainerDown",
                "name": "demo-nginx",
                "severity": "critical",
                "remediation": "restart",
            },
            "annotations": {"summary": "Container demo-nginx is down"},
            "status": {"state": "active"},
            "startsAt": "2026-12-05T05:00:00Z",
            "updatedAt": "2026-12-05T05:00:00Z",
        }
    ]
    obs.query_prometheus.return_value = [
        {"metric": {"name": "demo-nginx"}, "value": [1700000000, "12.5"]}
    ]
    obs.query_prometheus_range.return_value = [
        {"metric": {"name": "demo-nginx"}, "values": [[1700000000, "12.5"]]}
    ]
    obs.get_prometheus_targets.return_value = [
        {"labels": {"job": "cadvisor", "instance": "cadvisor:8080"}, "health": "up"}
    ]
    obs.check_all_services.return_value = [
        {"service": "remediation-engine", "healthy": True, "status_code": 200, "detail": "OK"},
        {"service": "portal", "healthy": True, "status_code": 200, "detail": "OK"},
    ]
    return obs


def _build_portal_client(
    settings: Settings,
    metrics: MetricsRecorder,
    mock_docker: MagicMock,
    service: RemediationService,
    clock: FakeClock,
) -> tuple[TestClient, MagicMock]:
    obs = _build_mock_obs()
    auth = AuthManager(
        admin_user=settings.portal_admin_user,
        admin_password=settings.portal_admin_password,
        session_secret=settings.portal_session_secret,
        rate_limit_attempts=3,
        rate_limit_window_seconds=60,
        time_fn=clock,
    )
    chaos = ChaosManager(remediator=service, sleep_fn=lambda _s: None)
    app = create_app(
        settings=settings,
        service=service,
        metrics=metrics,
        obs_client=obs,
        auth_manager=auth,
        chaos_manager=chaos,
    )
    return TestClient(app), obs


def test_auth_manager_tokens_and_rate_limit(clock: FakeClock) -> None:
    auth = AuthManager(
        admin_user="admin",
        admin_password="SecretPassword!",
        session_secret="super-secret-signing-key",
        session_ttl_seconds=60,
        rate_limit_attempts=2,
        rate_limit_window_seconds=30,
        time_fn=clock,
    )
    assert auth.verify_credentials("admin", "SecretPassword!") is True
    assert auth.verify_credentials("admin", "wrong") is False

    token = auth.create_session_token("admin")
    assert auth.verify_session_token(token) == "admin"
    assert auth.verify_session_token(f"{token}tamper") is None

    clock.advance(61)
    assert auth.verify_session_token(token) is None

    # Rate limit triggers after 2 failures
    assert auth.check_rate_limit("1.2.3.4")[0] is True
    auth.record_failure("1.2.3.4")
    auth.record_failure("1.2.3.4")
    allowed, retry_after = auth.check_rate_limit("1.2.3.4")
    assert allowed is False
    assert retry_after >= 1.0


def test_api_routes_require_auth_and_login_sets_httponly_cookie(
    settings: Settings,
    metrics: MetricsRecorder,
    mock_docker: MagicMock,
    service: RemediationService,
    clock: FakeClock,
) -> None:
    client, _obs = _build_portal_client(settings, metrics, mock_docker, service, clock)

    # Protected endpoints return 401 when unauthenticated
    for path in (
        "/api/me",
        "/api/overview",
        "/api/containers",
        "/api/alerts",
        "/api/history",
        "/api/quarantine",
        "/api/health/all",
        "/api/chaos/status",
    ):
        assert client.get(path).status_code == 401

    assert client.post("/api/chaos/kill").status_code == 401
    assert client.post("/api/quarantine/demo-crashloop/release").status_code == 401

    # Rate-limiting on failed logins
    for _ in range(3):
        bad = client.post("/api/login", json={"username": "admin", "password": "wrong"})
        assert bad.status_code == 401
    limited = client.post("/api/login", json={"username": "admin", "password": "wrong"})
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers

    # Advance past rate limit window -> valid login succeeds
    clock.advance(61)
    ok = client.post(
        "/api/login",
        json={"username": settings.portal_admin_user, "password": settings.portal_admin_password},
    )
    assert ok.status_code == 200
    assert ok.json() == {"authenticated": True, "user": settings.portal_admin_user}
    set_cookie = ok.headers.get("set-cookie", "")
    assert SESSION_COOKIE_NAME in set_cookie
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()

    assert client.get("/api/me").status_code == 200
    assert client.post("/api/logout").status_code == 200
    assert client.get("/api/me").status_code == 401


def test_authenticated_portal_views_and_quarantine_release(
    settings: Settings,
    metrics: MetricsRecorder,
    mock_docker: MagicMock,
    service: RemediationService,
    clock: FakeClock,
) -> None:
    demo = make_container(
        name="demo-nginx",
        status="running",
        labels={"autoheal.enable": "true", "demo": "true"},
    )
    mock_docker.containers.list.return_value = [demo]
    mock_docker.containers.get.return_value = demo

    # Seed history & guard tracking
    service.handle_webhook(
        AlertmanagerWebhook(**make_webhook_payload(container_name="demo-nginx")),
        correlation_id="corr-seed",
    )

    client, _obs = _build_portal_client(settings, metrics, mock_docker, service, clock)
    login_resp = client.post(
        "/api/login",
        json={"username": settings.portal_admin_user, "password": settings.portal_admin_password},
    )
    assert login_resp.status_code == 200

    ov = client.get("/api/overview")
    assert ov.status_code == 200
    assert ov.json()["cards"]["running_containers"] == 1
    assert ov.json()["cards"]["alerts_firing"] == 1
    assert ov.json()["cards"]["remediations_24h"] == 1

    ct = client.get("/api/containers")
    assert ct.status_code == 200
    assert ct.json()[0]["name"] == "demo-nginx"
    assert ct.json()[0]["demo"] is True

    detail = client.get("/api/containers/demo-nginx")
    assert detail.status_code == 200
    assert detail.json()["name"] == "demo-nginx"
    assert len(detail.json()["actions"]) == 1

    alerts = client.get("/api/alerts")
    assert alerts.status_code == 200
    assert alerts.json()[0]["alertname"] == "ContainerDown"

    hist = client.get("/api/history?action=restart&result=success")
    assert hist.status_code == 200
    assert len(hist.json()) == 1

    health_all = client.get("/api/health/all")
    assert health_all.status_code == 200
    assert health_all.json()["version"] == "2.0.0"

    rel = client.post("/api/quarantine/demo-nginx/release")
    assert rel.status_code == 200
    assert rel.json()["released"] is True


def test_chaos_restricts_to_demo_labeled_and_blocks_non_demo(
    settings: Settings,
    metrics: MetricsRecorder,
    mock_docker: MagicMock,
    service: RemediationService,
    clock: FakeClock,
) -> None:
    client, _obs = _build_portal_client(settings, metrics, mock_docker, service, clock)
    client.post(
        "/api/login",
        json={"username": settings.portal_admin_user, "password": settings.portal_admin_password},
    )

    # Unknown scenario -> 400
    assert client.post("/api/chaos/unknown").status_code == 400

    # Existing container WITHOUT demo=true -> 403 Forbidden
    unlabeled = make_container(
        name="demo-nginx", status="running", labels={"autoheal.enable": "true"}
    )
    mock_docker.containers.get.return_value = unlabeled
    forbidden = client.post("/api/chaos/kill")
    assert forbidden.status_code == 403
    unlabeled.stop.assert_not_called()

    # Valid demo=true container -> stops cleanly
    labeled = make_container(
        name="demo-nginx",
        status="running",
        labels={"autoheal.enable": "true", "demo": "true"},
    )
    mock_docker.containers.get.return_value = labeled
    ok_kill = client.post("/api/chaos/kill")
    assert ok_kill.status_code == 200
    assert ok_kill.json()["status"] == "stopped"
    labeled.stop.assert_called_once()

    # Creating missing demo container enforces strict limits and demo=true
    created_container = make_container(
        name="demo-cpu-burner",
        status="running",
        labels={"autoheal.enable": "true", "demo": "true"},
    )

    def _get_side_effect(cname: str) -> MagicMock:
        if cname == "remediation-engine":
            eng = MagicMock()
            eng.attrs = {"NetworkSettings": {"Networks": {"monitoring": {}}}}
            return eng
        raise NotFound("not found")

    mock_docker.containers.get.side_effect = _get_side_effect
    mock_docker.containers.run.return_value = created_container
    ok_cpu = client.post("/api/chaos/cpu")
    assert ok_cpu.status_code == 200
    _, run_kwargs = mock_docker.containers.run.call_args
    assert run_kwargs["labels"] == {"autoheal.enable": "true", "demo": "true"}
    assert run_kwargs["mem_limit"] == "64m"
    assert run_kwargs["pids_limit"] == 32

    # Status and clean endpoints
    status_resp = client.get("/api/chaos/status")
    assert status_resp.status_code == 200
    assert len(status_resp.json()["targets"]) == 5

    mock_docker.containers.list.return_value = [labeled]
    clean_resp = client.post("/api/chaos/clean")
    assert clean_resp.status_code == 200
    assert clean_resp.json()["removed"] == ["demo-nginx"]
    labeled.remove.assert_called_once_with(force=True)


def test_webhook_stays_accessible_and_checks_optional_shared_secret(
    settings: Settings,
    metrics: MetricsRecorder,
    mock_docker: MagicMock,
    clock: FakeClock,
) -> None:
    secured_settings = settings.model_copy(update={"webhook_shared_secret": "alert-secret-123"})
    svc = RemediationService(settings=secured_settings, metrics=metrics, docker_client=mock_docker)
    target = make_container(name="demo-nginx", status="exited")
    mock_docker.containers.get.return_value = target

    client, _obs = _build_portal_client(secured_settings, metrics, mock_docker, svc, clock)

    # Unauthenticated portal session still cannot hit /api/*, while /webhook checks secret
    no_secret = client.post("/webhook", json=make_webhook_payload(container_name="demo-nginx"))
    assert no_secret.status_code == 403

    with_secret = client.post(
        "/webhook",
        json=make_webhook_payload(container_name="demo-nginx"),
        headers={"X-Webhook-Secret": "alert-secret-123"},
    )
    assert with_secret.status_code == 200
    assert with_secret.json()["outcomes"][0]["result"] == "success"
