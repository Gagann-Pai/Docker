"""Safe Docker resource pruning for stopped containers and dangling images."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import docker
from docker.errors import APIError, DockerException

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PruneReport:
    """Summary of a prune (or dry-run prune) execution."""

    dry_run: bool
    containers_deleted: list[str] = field(default_factory=list)
    images_deleted: list[str] = field(default_factory=list)
    space_reclaimed_bytes: int = 0
    detail: str = ""


class SafeDockerPruner:
    """Prunes only stopped non-protected containers and dangling images.

    Safety guarantees:
    - Never calls ``volumes.prune()`` (persistent data volumes are untouched).
    - Never stops or removes running containers.
    - Never removes tagged/named images (only ``dangling=True``).
    - Excludes containers carrying ``autoheal.protected=true``.
    """

    def __init__(self, prune_until_hours: int = 1) -> None:
        self.prune_until_hours = prune_until_hours

    def _build_container_filters(self) -> dict[str, Any]:
        filters: dict[str, Any] = {"label!": ["autoheal.protected=true"]}
        if self.prune_until_hours > 0:
            filters["until"] = f"{self.prune_until_hours}h"
        return filters

    def prune(self, client: docker.DockerClient, dry_run: bool = False) -> PruneReport:
        """Execute (or simulate when ``dry_run=True``) safe pruning."""
        container_filters = self._build_container_filters()
        image_filters = {"dangling": True}

        if dry_run:
            stopped_candidates = client.containers.list(
                all=True,
                filters={"status": "exited"},
            )
            candidate_names = [
                getattr(c, "name", getattr(c, "id", "unknown"))
                for c in stopped_candidates
                if (getattr(c, "labels", None) or {}).get("autoheal.protected", "").lower()
                != "true"
            ]
            dangling_images = client.images.list(filters=image_filters)
            dangling_ids = [
                getattr(img, "short_id", getattr(img, "id", "")) for img in dangling_images
            ]
            detail = (
                f"DRY_RUN: would prune up to {len(candidate_names)} stopped container(s) "
                f"and {len(dangling_ids)} dangling image(s)"
            )
            logger.info(
                detail,
                extra={
                    "dry_run": True,
                    "candidate_containers": candidate_names,
                    "dangling_images": dangling_ids,
                },
            )
            return PruneReport(
                dry_run=True,
                containers_deleted=candidate_names,
                images_deleted=dangling_ids,
                space_reclaimed_bytes=0,
                detail=detail,
            )

        try:
            container_res = client.containers.prune(filters=container_filters)
            image_res = client.images.prune(filters=image_filters)
        except (APIError, DockerException) as exc:
            logger.error("Docker prune operation failed", extra={"error": str(exc)})
            raise

        containers_deleted: list[str] = container_res.get("ContainersDeleted") or []
        raw_images: list[dict[str, str]] = image_res.get("ImagesDeleted") or []
        images_deleted = [
            entry.get("Deleted") or entry.get("Untagged") or str(entry) for entry in raw_images
        ]
        reclaimed = int(container_res.get("SpaceReclaimed") or 0) + int(
            image_res.get("SpaceReclaimed") or 0
        )

        detail = (
            f"Pruned {len(containers_deleted)} stopped container(s) and "
            f"{len(images_deleted)} dangling image(s), reclaimed {reclaimed} bytes"
        )
        logger.info(
            detail,
            extra={
                "dry_run": False,
                "containers_deleted": len(containers_deleted),
                "images_deleted": len(images_deleted),
                "space_reclaimed_bytes": reclaimed,
            },
        )
        return PruneReport(
            dry_run=False,
            containers_deleted=containers_deleted,
            images_deleted=images_deleted,
            space_reclaimed_bytes=reclaimed,
            detail=detail,
        )
