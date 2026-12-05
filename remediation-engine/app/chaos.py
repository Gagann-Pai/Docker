"""Guarded chaos scenario runner restricted strictly to demo=true containers."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

import docker
from docker.errors import APIError, DockerException, NotFound
from docker.types import LogConfig

from app.remediator import RemediationService

logger = logging.getLogger(__name__)


class ChaosForbiddenError(Exception):
    """Raised when a chaos request violates demo=true or protection rules."""


class ChaosUnknownScenarioError(Exception):
    """Raised when an unsupported chaos scenario name is requested."""


@dataclass(frozen=True)
class DemoTargetSpec:
    """Strictly bounded container specification for Demo Lab scenarios."""

    scenario: str
    container_name: str
    image: str
    command: list[str] | str | None
    mem_limit: str
    nano_cpus: int
    pids_limit: int
    log_max_size: str = "10m"
    log_max_file: str = "3"


DEMO_SPECS: dict[str, DemoTargetSpec] = {
    "kill": DemoTargetSpec(
        scenario="kill",
        container_name="demo-nginx",
        image="nginx:1.27.5-alpine",
        command=None,
        mem_limit="64m",
        nano_cpus=250_000_000,
        pids_limit=64,
    ),
    "cpu": DemoTargetSpec(
        scenario="cpu",
        container_name="demo-cpu-burner",
        image="python:3.12.15-slim",
        command=[
            "python",
            "-c",
            (
                "import math; val=1.0001\n"
                "while True:\n"
                "    for _ in range(200000): val=math.sqrt(val*val+1.0001)"
            ),
        ],
        mem_limit="64m",
        nano_cpus=1_000_000_000,
        pids_limit=32,
    ),
    "memory": DemoTargetSpec(
        scenario="memory",
        container_name="demo-mem-leaker",
        image="python:3.12.15-slim",
        command=[
            "python",
            "-c",
            (
                "import time; chunks=[]\n"
                "while True:\n"
                "    if len(chunks)<28: chunks.append(bytearray(4*1024*1024))\n"
                "    time.sleep(3)"
            ),
        ],
        mem_limit="128m",
        nano_cpus=250_000_000,
        pids_limit=32,
    ),
    "crashloop": DemoTargetSpec(
        scenario="crashloop",
        container_name="demo-crashloop",
        image="alpine:3.21.3",
        command=["sh", "-c", "echo 'demo-crashloop: simulated fatal startup error'; exit 1"],
        mem_limit="32m",
        nano_cpus=100_000_000,
        pids_limit=16,
    ),
    "logs": DemoTargetSpec(
        scenario="logs",
        container_name="demo-log-spammer",
        image="alpine:3.21.3",
        command=[
            "sh",
            "-c",
            (
                "i=0; while true; do i=$((i+1)); "
                'echo "[SPAM-$i] synthetic log line 0123456789abcdef"; '
                "if [ $((i % 200)) -eq 0 ]; then sleep 0.1; fi; done"
            ),
        ],
        mem_limit="32m",
        nano_cpus=200_000_000,
        pids_limit=32,
        log_max_size="2m",
        log_max_file="2",
    ),
}


class ChaosManager:
    """Runs bounded chaos drills only against containers labeled ``demo=true``."""

    def __init__(
        self,
        remediator: RemediationService,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.remediator = remediator
        self._sleep = sleep_fn

    def _detect_network_name(self, client: docker.DockerClient) -> str:
        try:
            self_container = client.containers.get("remediation-engine")
            networks = (self_container.attrs or {}).get("NetworkSettings", {}).get("Networks", {})
            if networks:
                return str(next(iter(networks.keys())))
        except DockerException:
            pass
        return "monitoring"

    def _assert_demo_allowed(self, container_name: str, container: Any | None = None) -> None:
        if self.remediator.is_protected(container_name, container):
            raise ChaosForbiddenError(
                f"Container '{container_name}' belongs to the protected monitoring stack"
            )
        if container is not None:
            labels = getattr(container, "labels", None) or {}
            if labels.get("demo", "").lower() != "true":
                raise ChaosForbiddenError(
                    f"Container '{container_name}' does not carry required label demo=true"
                )

    def _ensure_demo_container(self, client: docker.DockerClient, spec: DemoTargetSpec) -> Any:
        try:
            existing = client.containers.get(spec.container_name)
            self._assert_demo_allowed(spec.container_name, existing)
            return existing
        except NotFound:
            pass

        self._assert_demo_allowed(spec.container_name)
        network_name = self._detect_network_name(client)
        log_cfg = LogConfig(
            type="json-file",
            config={"max-size": spec.log_max_size, "max-file": spec.log_max_file},
        )
        create_kwargs: dict[str, Any] = {
            "image": spec.image,
            "name": spec.container_name,
            "detach": True,
            "labels": {"autoheal.enable": "true", "demo": "true"},
            "mem_limit": spec.mem_limit,
            "nano_cpus": spec.nano_cpus,
            "pids_limit": spec.pids_limit,
            "log_config": log_cfg,
            "network": network_name,
        }
        if spec.command is not None:
            create_kwargs["command"] = spec.command

        logger.info(
            "Creating bounded demo container",
            extra={"container": spec.container_name, "scenario": spec.scenario},
        )
        return client.containers.run(**create_kwargs)

    def trigger(self, scenario: str) -> dict[str, Any]:
        """Execute a chaos scenario or clean demo containers."""
        normalized = scenario.strip().lower()
        client = self.remediator.get_docker_client()

        if normalized == "clean":
            return self.clean_demo_containers(client)

        spec = DEMO_SPECS.get(normalized)
        if spec is None:
            raise ChaosUnknownScenarioError(
                f"Unknown scenario '{scenario}'. Valid: {', '.join([*DEMO_SPECS.keys(), 'clean'])}"
            )

        self._assert_demo_allowed(spec.container_name)
        if self.remediator.settings.dry_run:
            return {
                "scenario": normalized,
                "container": spec.container_name,
                "status": "dry_run",
                "message": f"DRY_RUN active: would trigger '{normalized}' on {spec.container_name}",
            }

        if normalized == "kill":
            return self._run_kill_scenario(client, spec)

        container = self._ensure_demo_container(client, spec)
        container.reload()
        if getattr(container, "status", "") != "running":
            container.start()
        return {
            "scenario": normalized,
            "container": spec.container_name,
            "status": "triggered",
            "message": f"Started bounded chaos target '{spec.container_name}' ({spec.mem_limit})",
        }

    def _run_kill_scenario(
        self, client: docker.DockerClient, spec: DemoTargetSpec
    ) -> dict[str, Any]:
        existed = True
        try:
            container = client.containers.get(spec.container_name)
            self._assert_demo_allowed(spec.container_name, container)
        except NotFound:
            existed = False
            container = self._ensure_demo_container(client, spec)

        container.reload()
        if getattr(container, "status", "") != "running":
            container.start()
            existed = False

        # If just started, give cAdvisor a brief scrape cycle so container_last_seen exists
        if not existed:
            self._sleep(12)

        container.stop(timeout=2)
        logger.info(
            "Stopped demo container for kill chaos drill",
            extra={"container": spec.container_name},
        )
        return {
            "scenario": "kill",
            "container": spec.container_name,
            "status": "stopped",
            "message": (
                f"Stopped '{spec.container_name}'. ContainerDown alert will trigger "
                "auto-remediation within ~45-60s."
            ),
        }

    def clean_demo_containers(self, client: docker.DockerClient | None = None) -> dict[str, Any]:
        """Stop and remove only containers carrying label ``demo=true``."""
        docker_client = client or self.remediator.get_docker_client()
        removed: list[str] = []
        for container in docker_client.containers.list(all=True, filters={"label": "demo=true"}):
            name = getattr(container, "name", "")
            if self.remediator.is_protected(name, container):
                continue
            try:
                container.remove(force=True)
                self.remediator.reset_guard(name)
                removed.append(name)
            except APIError as exc:
                logger.warning(
                    "Failed to remove demo container", extra={"container": name, "error": str(exc)}
                )
        return {
            "scenario": "clean",
            "container": None,
            "status": "cleaned",
            "removed": removed,
            "message": f"Removed {len(removed)} demo=true container(s).",
        }

    def get_demo_status(self) -> list[dict[str, Any]]:
        """Return live container status for all defined demo targets."""
        client = self.remediator.get_docker_client()
        snapshot = self.remediator.get_guard_snapshot()
        statuses: list[dict[str, Any]] = []
        for scenario, spec in DEMO_SPECS.items():
            state = "not_created"
            demo_labeled = False
            autoheal_enabled = False
            try:
                c = client.containers.get(spec.container_name)
                state = getattr(c, "status", "unknown")
                labels = getattr(c, "labels", None) or {}
                demo_labeled = labels.get("demo", "").lower() == "true"
                autoheal_enabled = labels.get("autoheal.enable", "").lower() == "true"
            except NotFound:
                pass
            except DockerException:
                state = "error"
            guard_info = snapshot.get(spec.container_name, {})
            statuses.append(
                {
                    "scenario": scenario,
                    "container": spec.container_name,
                    "state": state,
                    "demo_labeled": demo_labeled,
                    "autoheal_enabled": autoheal_enabled,
                    "quarantined": bool(guard_info.get("quarantined", False)),
                    "restarts_in_window": int(guard_info.get("restarts_in_window", 0)),
                }
            )
        return statuses
