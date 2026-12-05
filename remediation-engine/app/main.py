"""FastAPI application entrypoint for the Auto-Remediation Engine."""

from __future__ import annotations

import hmac
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status

from app.auth import AuthManager
from app.chaos import ChaosManager
from app.clients import ObservabilityClient
from app.config import Settings, configure_logging
from app.metrics import MetricsRecorder
from app.models import ActionOutcome, AlertmanagerWebhook, HealthResponse, WebhookResponse
from app.portal_routes import router as portal_router
from app.remediator import RemediationService

logger = logging.getLogger(__name__)


def get_service(request: Request) -> RemediationService:
    """Dependency returning the active RemediationService from app state."""
    return request.app.state.service


ServiceDep = Annotated[RemediationService, Depends(get_service)]


def create_app(
    settings: Settings | None = None,
    service: RemediationService | None = None,
    metrics: MetricsRecorder | None = None,
    obs_client: ObservabilityClient | None = None,
    auth_manager: AuthManager | None = None,
    chaos_manager: ChaosManager | None = None,
) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    resolved_settings = settings or Settings()
    configure_logging(resolved_settings.log_level)
    resolved_metrics = metrics or MetricsRecorder()
    resolved_service = service or RemediationService(
        settings=resolved_settings,
        metrics=resolved_metrics,
    )
    resolved_obs = obs_client or ObservabilityClient(
        prometheus_base_url=resolved_settings.prometheus_base_url,
        alertmanager_base_url=resolved_settings.alertmanager_base_url,
        cadvisor_base_url=resolved_settings.cadvisor_base_url,
        grafana_base_url=resolved_settings.grafana_base_url,
        portal_base_url=resolved_settings.portal_base_url,
    )
    resolved_auth = auth_manager or AuthManager(
        admin_user=resolved_settings.portal_admin_user,
        admin_password=resolved_settings.portal_admin_password,
        session_secret=resolved_settings.portal_session_secret,
        session_ttl_seconds=resolved_settings.portal_session_ttl_seconds,
        rate_limit_attempts=resolved_settings.login_rate_limit_attempts,
        rate_limit_window_seconds=resolved_settings.login_rate_limit_window_seconds,
    )
    resolved_chaos = chaos_manager or ChaosManager(remediator=resolved_service)
    started_at = time.monotonic()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Starting Auto-Remediation Engine",
            extra={
                "version": resolved_settings.app_version,
                "dry_run": resolved_settings.dry_run,
                "log_level": resolved_settings.log_level,
            },
        )
        yield
        logger.info("Shutting down Auto-Remediation Engine")

    app = FastAPI(
        title="Docker Auto-Remediation Engine",
        version=resolved_settings.app_version,
        description=(
            "Receives Alertmanager webhooks and powers the Self-Healing Control Center API."
        ),
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.metrics = resolved_metrics
    app.state.service = resolved_service
    app.state.obs_client = resolved_obs
    app.state.auth = resolved_auth
    app.state.chaos = resolved_chaos
    app.state.started_at = started_at

    app.include_router(portal_router)

    @app.get("/health", response_model=HealthResponse)
    def health(svc: ServiceDep) -> HealthResponse:
        docker_ok = svc.ping_docker()
        return HealthResponse(
            status="healthy" if docker_ok else "degraded",
            docker_connected=docker_ok,
            dry_run=svc.settings.dry_run,
            uptime_seconds=round(time.monotonic() - app.state.started_at, 2),
            details={"quarantined_containers": svc.guard.quarantined_count()},
        )

    @app.get("/metrics")
    def metrics_endpoint() -> Response:
        return Response(
            content=app.state.metrics.render(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    @app.get("/history", response_model=list[ActionOutcome])
    def history(
        svc: ServiceDep,
        limit: Annotated[int, Query(ge=1, le=500)] = 50,
    ) -> list[ActionOutcome]:
        return svc.get_history(limit=limit)

    @app.get("/quarantine")
    def quarantine_status(svc: ServiceDep) -> dict[str, object]:
        snapshot = svc.get_guard_snapshot()
        return {
            "quarantined_count": svc.guard.quarantined_count(),
            "containers": snapshot,
        }

    @app.post("/quarantine/{container_name}/reset")
    def reset_quarantine(
        container_name: str,
        svc: ServiceDep,
    ) -> dict[str, object]:
        was_present = svc.reset_guard(container_name)
        return {"container": container_name, "reset": was_present}

    @app.post("/prune")
    def prune_resources(
        svc: ServiceDep,
        dry_run: Annotated[bool | None, Query()] = None,
    ) -> dict[str, object]:
        report = svc.run_prune(dry_run=dry_run)
        return {
            "dry_run": report.dry_run,
            "containers_deleted": report.containers_deleted,
            "images_deleted": report.images_deleted,
            "space_reclaimed_bytes": report.space_reclaimed_bytes,
            "detail": report.detail,
        }

    @app.post("/webhook", response_model=WebhookResponse)
    def webhook(
        payload: AlertmanagerWebhook,
        svc: ServiceDep,
        x_webhook_secret: Annotated[str | None, Header()] = None,
    ) -> WebhookResponse:
        expected_secret = svc.settings.webhook_shared_secret.strip()
        if expected_secret:
            provided = (x_webhook_secret or "").strip()
            if not hmac.compare_digest(provided, expected_secret):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Invalid webhook secret",
                )

        correlation_id = str(uuid.uuid4())
        logger.info(
            "Received Alertmanager webhook",
            extra={
                "correlation_id": correlation_id,
                "status": payload.status,
                "alert_count": len(payload.alerts),
            },
        )
        return svc.handle_webhook(payload=payload, correlation_id=correlation_id)

    return app


app = create_app()
