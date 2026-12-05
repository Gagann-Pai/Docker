"""Authenticated Portal API routes under /api."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

from docker.errors import DockerException, NotFound
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from app.auth import SESSION_COOKIE_NAME, AuthManager
from app.chaos import ChaosForbiddenError, ChaosManager, ChaosUnknownScenarioError
from app.clients import ObservabilityClient
from app.remediator import RemediationService

logger = logging.getLogger(__name__)


class LoginRequest(BaseModel):
    """Credentials payload for POST /api/login."""

    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


def get_service(request: Request) -> RemediationService:
    return request.app.state.service


def get_auth(request: Request) -> AuthManager:
    return request.app.state.auth


def get_obs(request: Request) -> ObservabilityClient:
    return request.app.state.obs_client


def get_chaos(request: Request) -> ChaosManager:
    return request.app.state.chaos


def require_portal_auth(request: Request) -> str:
    """FastAPI dependency enforcing valid HttpOnly session cookie."""
    auth: AuthManager = request.app.state.auth
    token = request.cookies.get(SESSION_COOKIE_NAME)
    user = auth.verify_session_token(token)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    return user


ServiceDep = Annotated[RemediationService, Depends(get_service)]
AuthDep = Annotated[AuthManager, Depends(get_auth)]
ObsDep = Annotated[ObservabilityClient, Depends(get_obs)]
ChaosDep = Annotated[ChaosManager, Depends(get_chaos)]
CurrentUserDep = Annotated[str, Depends(require_portal_auth)]

router = APIRouter(prefix="/api", tags=["portal"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _parse_uptime_seconds(container: Any) -> float | None:
    attrs = getattr(container, "attrs", None) or {}
    state = attrs.get("State", {})
    if getattr(container, "status", "") != "running" and not state.get("Running"):
        return None
    started_raw = state.get("StartedAt")
    if not started_raw or not isinstance(started_raw, str):
        return None
    try:
        normalized = started_raw.replace("Z", "+00:00")
        if "." in normalized:
            head, tail = normalized.split(".", 1)
            tz_idx = max(tail.find("+"), tail.find("-"))
            if tz_idx != -1:
                normalized = f"{head}.{tail[:tz_idx][:6]}{tail[tz_idx:]}"
        dt = datetime.fromisoformat(normalized)
        return max(0.0, (datetime.now(tz=timezone.utc) - dt).total_seconds())
    except ValueError:
        return None


def _series_map(results: list[dict[str, Any]]) -> dict[str, float]:
    mapping: dict[str, float] = {}
    for item in results:
        name = str(item.get("metric", {}).get("name", "")).strip().lstrip("/")
        value_pair = item.get("value", [])
        if name and len(value_pair) >= 2:
            try:
                mapping[name] = round(float(value_pair[1]), 2)
            except (TypeError, ValueError):
                pass
    return mapping


def _format_range_series(
    results: list[dict[str, Any]], max_series: int = 8
) -> list[dict[str, Any]]:
    formatted: list[dict[str, Any]] = []
    for item in results[:max_series]:
        name = str(item.get("metric", {}).get("name", "total")).strip().lstrip("/") or "total"
        points = []
        for ts, val in item.get("values", []):
            try:
                points.append({"t": float(ts) * 1000.0, "v": round(float(val), 2)})
            except (TypeError, ValueError):
                continue
        formatted.append({"name": name, "points": points})
    return formatted


@router.post("/login")
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    auth: AuthDep,
    svc: ServiceDep,
) -> dict[str, Any]:
    client_ip = _client_ip(request)
    allowed, retry_after = auth.check_rate_limit(client_ip)
    if not allowed:
        response.headers["Retry-After"] = str(int(retry_after))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed login attempts. Try again in {int(retry_after)}s.",
        )

    if not auth.verify_credentials(payload.username, payload.password):
        auth.record_failure(client_ip)
        logger.warning("Failed portal login attempt", extra={"client_ip": client_ip})
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
        )

    auth.reset_failures(client_ip)
    token = auth.create_session_token(payload.username)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=svc.settings.portal_cookie_secure,
        max_age=svc.settings.portal_session_ttl_seconds,
        path="/",
    )
    logger.info("Portal user logged in", extra={"user": payload.username, "client_ip": client_ip})
    return {"authenticated": True, "user": payload.username}


@router.post("/logout")
def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/", samesite="lax")
    return {"authenticated": False}


@router.get("/me")
def me(user: CurrentUserDep) -> dict[str, Any]:
    return {"authenticated": True, "user": user}


@router.get("/overview")
def overview(_user: CurrentUserDep, svc: ServiceDep, obs: ObsDep) -> dict[str, Any]:
    containers: list[Any] = []
    try:
        containers = svc.get_docker_client().containers.list(all=True)
    except DockerException as exc:
        logger.warning("Docker list failed in overview", extra={"error": str(exc)})

    running_count = sum(1 for c in containers if getattr(c, "status", "") == "running")
    am_alerts = obs.get_alertmanager_alerts()
    alerts_firing = sum(
        1 for a in am_alerts if str(a.get("status", {}).get("state", "active")) == "active"
    )

    cutoff = datetime.now(tz=timezone.utc) - timedelta(hours=24)
    all_history = svc.get_history(limit=svc.settings.history_limit)
    remediations_24h = sum(
        1 for item in all_history if item.timestamp >= cutoff and item.result != "resolved"
    )

    cpu_trend = _format_range_series(
        obs.query_prometheus_range(
            'topk(6, sum by (name) (rate(container_cpu_usage_seconds_total{name!=""}[1m])) * 100)',
            minutes=30,
            step="30s",
        )
    )
    mem_trend = _format_range_series(
        obs.query_prometheus_range(
            'topk(6, max by (name) (container_memory_working_set_bytes{name!=""}) / 1048576)',
            minutes=30,
            step="30s",
        )
    )

    return {
        "cards": {
            "running_containers": running_count,
            "total_containers": len(containers),
            "alerts_firing": alerts_firing,
            "remediations_24h": remediations_24h,
            "quarantined_containers": svc.guard.quarantined_count(),
        },
        "dry_run": svc.settings.dry_run,
        "cpu_trend": cpu_trend,
        "memory_trend": mem_trend,
        "recent_actions": [item.model_dump(mode="json") for item in all_history[:10]],
    }


@router.get("/containers")
def list_containers(_user: CurrentUserDep, svc: ServiceDep, obs: ObsDep) -> list[dict[str, Any]]:
    try:
        raw_containers = svc.get_docker_client().containers.list(all=True)
    except DockerException as exc:
        raise HTTPException(status_code=503, detail=f"Docker API error: {exc}") from exc

    cpu_map = _series_map(
        obs.query_prometheus(
            'sum by (name) (rate(container_cpu_usage_seconds_total{name!=""}[1m])) * 100'
        )
    )
    mem_bytes_map = _series_map(
        obs.query_prometheus('max by (name) (container_memory_working_set_bytes{name!=""})')
    )
    mem_limit_map = _series_map(
        obs.query_prometheus('max by (name) (container_spec_memory_limit_bytes{name!=""})')
    )
    guard_snap = svc.get_guard_snapshot()

    items: list[dict[str, Any]] = []
    for c in raw_containers:
        name = str(getattr(c, "name", "")).strip().lstrip("/")
        labels: dict[str, str] = getattr(c, "labels", None) or {}
        mem_used = mem_bytes_map.get(name, 0.0)
        mem_lim = mem_limit_map.get(name, 0.0)
        mem_pct = round((mem_used / mem_lim) * 100.0, 2) if mem_lim > 0 else None
        image_tags = getattr(getattr(c, "image", None), "tags", None) or []
        image_name = image_tags[0] if image_tags else str(getattr(c, "image", ""))
        items.append(
            {
                "name": name,
                "id": str(getattr(c, "short_id", "")),
                "image": image_name,
                "state": getattr(c, "status", "unknown"),
                "cpu_percent": cpu_map.get(name, 0.0),
                "memory_mb": round(mem_used / 1_048_576.0, 2),
                "memory_limit_mb": round(mem_lim / 1_048_576.0, 2) if mem_lim > 0 else None,
                "memory_percent": mem_pct,
                "uptime_seconds": _parse_uptime_seconds(c),
                "autoheal": labels.get(svc.settings.autoheal_label, "").lower() == "true",
                "demo": labels.get("demo", "").lower() == "true",
                "protected": svc.is_protected(name, c),
                "quarantined": bool(guard_snap.get(name, {}).get("quarantined", False)),
            }
        )
    items.sort(key=lambda item: (item["state"] != "running", item["name"]))
    return items


@router.get("/containers/{name}")
def container_detail(
    name: str,
    _user: CurrentUserDep,
    svc: ServiceDep,
    obs: ObsDep,
) -> dict[str, Any]:
    try:
        container = svc.get_docker_client().containers.get(name)
    except NotFound as exc:
        raise HTTPException(status_code=404, detail=f"Container '{name}' not found") from exc
    except DockerException as exc:
        raise HTTPException(status_code=503, detail=f"Docker API error: {exc}") from exc

    labels: dict[str, str] = getattr(container, "labels", None) or {}
    attrs: dict[str, Any] = getattr(container, "attrs", None) or {}
    state = attrs.get("State", {})
    safe_name = name.replace('"', "")

    cpu_query = (
        f'sum by (name) (rate(container_cpu_usage_seconds_total{{name="{safe_name}"}}[1m])) * 100'
    )
    cpu_series = _format_range_series(
        obs.query_prometheus_range(
            cpu_query,
            minutes=30,
            step="30s",
        ),
        max_series=1,
    )
    mem_series = _format_range_series(
        obs.query_prometheus_range(
            f'max by (name) (container_memory_working_set_bytes{{name="{safe_name}"}}) / 1048576',
            minutes=30,
            step="30s",
        ),
        max_series=1,
    )

    actions = [
        item.model_dump(mode="json")
        for item in svc.get_history(limit=svc.settings.history_limit)
        if item.container == name
    ][:20]
    alerts = _merged_alerts(svc, obs)
    container_alerts = [a for a in alerts if a.get("container") == name]
    guard_info = svc.get_guard_snapshot().get(name, {})

    return {
        "name": name,
        "id": str(getattr(container, "short_id", "")),
        "state": getattr(container, "status", "unknown"),
        "restart_count": int(attrs.get("RestartCount", 0) or 0),
        "started_at": state.get("StartedAt"),
        "uptime_seconds": _parse_uptime_seconds(container),
        "autoheal": labels.get(svc.settings.autoheal_label, "").lower() == "true",
        "demo": labels.get("demo", "").lower() == "true",
        "protected": svc.is_protected(name, container),
        "labels": labels,
        "guard": guard_info,
        "cpu_series": cpu_series,
        "memory_series": mem_series,
        "alerts": container_alerts,
        "actions": actions,
    }


def _merged_alerts(svc: RemediationService, obs: ObsDep) -> list[dict[str, Any]]:
    am_alerts = obs.get_alertmanager_alerts()
    merged: dict[tuple[str, str], dict[str, Any]] = {}

    for tracked in svc.get_tracked_alerts():
        key = (str(tracked.get("alertname", "unknown")), str(tracked.get("container", "unknown")))
        merged[key] = tracked

    for raw in am_alerts:
        labels = raw.get("labels", {})
        annotations = raw.get("annotations", {})
        alertname = str(labels.get("alertname", "unknown"))
        container = str(labels.get("name") or labels.get("container_name") or "unknown").lstrip("/")
        state = str(raw.get("status", {}).get("state", "active"))
        norm_status = "firing" if state == "active" else state
        merged[(alertname, container)] = {
            "alertname": alertname,
            "status": norm_status,
            "severity": str(labels.get("severity", "unknown")),
            "remediation": str(labels.get("remediation", "none")),
            "container": container,
            "summary": str(annotations.get("summary", "")),
            "description": str(annotations.get("description", "")),
            "startsAt": raw.get("startsAt"),
            "endsAt": raw.get("endsAt"),
            "updated_at": raw.get("updatedAt") or raw.get("startsAt") or "",
        }

    result = list(merged.values())
    result.sort(
        key=lambda item: (item.get("status") != "firing", str(item.get("updated_at", ""))),
        reverse=False,
    )
    return result


@router.get("/alerts")
def get_alerts(_user: CurrentUserDep, svc: ServiceDep, obs: ObsDep) -> list[dict[str, Any]]:
    return _merged_alerts(svc, obs)


@router.get("/history")
def get_history(
    _user: CurrentUserDep,
    svc: ServiceDep,
    container: Annotated[str | None, Query()] = None,
    action: Annotated[str | None, Query()] = None,
    result: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[dict[str, Any]]:
    items = svc.get_history(limit=svc.settings.history_limit)
    filtered = []
    for item in items:
        if container and (item.container or "").lower() != container.strip().lower():
            continue
        if action and item.action.lower() != action.strip().lower():
            continue
        if result and item.result.lower() != result.strip().lower():
            continue
        filtered.append(item.model_dump(mode="json"))
        if len(filtered) >= limit:
            break
    return filtered


@router.get("/quarantine")
def get_quarantine(_user: CurrentUserDep, svc: ServiceDep) -> dict[str, Any]:
    snapshot = svc.get_guard_snapshot()
    items = [{"container": name, **info} for name, info in snapshot.items()]
    items.sort(key=lambda item: (not item.get("quarantined", False), item["container"]))
    return {
        "quarantined_count": svc.guard.quarantined_count(),
        "items": items,
    }


@router.post("/quarantine/{name}/release")
def release_quarantine(
    name: str,
    user: CurrentUserDep,
    svc: ServiceDep,
) -> dict[str, Any]:
    released = svc.reset_guard(name)
    logger.info(
        "Portal user released container from quarantine",
        extra={"container": name, "released": released, "user": user},
    )
    return {"container": name, "released": released}


@router.get("/chaos/status")
def chaos_status(_user: CurrentUserDep, chaos: ChaosDep) -> dict[str, Any]:
    return {"targets": chaos.get_demo_status()}


@router.post("/chaos/{scenario}")
def trigger_chaos(
    scenario: str,
    user: CurrentUserDep,
    chaos: ChaosDep,
) -> dict[str, Any]:
    try:
        result = chaos.trigger(scenario)
        logger.info(
            "Chaos scenario executed via portal",
            extra={"scenario": scenario, "user": user, "container": result.get("container")},
        )
        return result
    except ChaosUnknownScenarioError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ChaosForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DockerException as exc:
        raise HTTPException(status_code=503, detail=f"Docker API error: {exc}") from exc


@router.get("/health/all")
def health_all(_user: CurrentUserDep, svc: ServiceDep, obs: ObsDep) -> dict[str, Any]:
    engine_ok = svc.ping_docker()
    services = obs.check_all_services(engine_healthy=engine_ok)
    targets = obs.get_prometheus_targets()
    return {
        "version": svc.settings.app_version,
        "dry_run": svc.settings.dry_run,
        "autoheal_label": svc.settings.autoheal_label,
        "guard": {
            "max_restarts": svc.settings.max_restarts,
            "restart_window_seconds": svc.settings.restart_window_seconds,
            "backoff_base_seconds": svc.settings.backoff_base_seconds,
            "backoff_max_seconds": svc.settings.backoff_max_seconds,
            "quarantine_cooldown_seconds": svc.settings.quarantine_cooldown_seconds,
            "stable_reset_seconds": svc.settings.stable_reset_seconds,
        },
        "services": services,
        "prometheus_targets": [
            {
                "job": t.get("labels", {}).get("job", ""),
                "instance": t.get("labels", {}).get("instance", ""),
                "health": t.get("health", "unknown"),
                "lastError": t.get("lastError", ""),
            }
            for t in targets
        ],
    }
