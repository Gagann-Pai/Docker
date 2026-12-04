"""FastAPI application entrypoint for the Auto-Remediation Engine."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Query, Request, Response

from app.config import Settings, configure_logging
from app.metrics import MetricsRecorder
from app.models import ActionOutcome, AlertmanagerWebhook, HealthResponse, WebhookResponse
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
) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    resolved_settings = settings or Settings()
    configure_logging(resolved_settings.log_level)
    resolved_metrics = metrics or MetricsRecorder()
    resolved_service = service or RemediationService(
        settings=resolved_settings,
        metrics=resolved_metrics,
    )
    started_at = time.monotonic()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Starting Auto-Remediation Engine",
            extra={"dry_run": resolved_settings.dry_run, "log_level": resolved_settings.log_level},
        )
        yield
        logger.info("Shutting down Auto-Remediation Engine")

    app = FastAPI(
        title="Docker Auto-Remediation Engine",
        version="0.1.0",
        description=(
            "Receives Alertmanager webhooks and executes guarded Docker container recovery."
        ),
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.metrics = resolved_metrics
    app.state.service = resolved_service
    app.state.started_at = started_at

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
    ) -> WebhookResponse:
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
