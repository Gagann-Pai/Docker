"""Tests for SafeDockerPruner safety guarantees and dry-run behavior."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from docker.errors import APIError

from app.pruner import SafeDockerPruner
from tests.conftest import make_container


def test_pruner_dry_run_skips_mutations() -> None:
    client = MagicMock()
    client.containers.list.return_value = [
        make_container("old-stopped", status="exited", labels={}),
        make_container("prometheus", status="exited", labels={"autoheal.protected": "true"}),
    ]
    dangling = MagicMock()
    dangling.short_id = "sha256:abc123"
    client.images.list.return_value = [dangling]

    pruner = SafeDockerPruner(prune_until_hours=2)
    report = pruner.prune(client, dry_run=True)

    assert report.dry_run is True
    assert report.containers_deleted == ["old-stopped"]
    assert report.images_deleted == ["sha256:abc123"]
    assert report.space_reclaimed_bytes == 0
    client.containers.prune.assert_not_called()
    client.images.prune.assert_not_called()
    client.volumes.prune.assert_not_called()


def test_pruner_executes_with_safe_filters_and_never_prunes_volumes() -> None:
    client = MagicMock()
    client.containers.prune.return_value = {
        "ContainersDeleted": ["dead-job"],
        "SpaceReclaimed": 2048,
    }
    client.images.prune.return_value = {
        "ImagesDeleted": [{"Deleted": "sha256:deadbeef"}],
        "SpaceReclaimed": 4096,
    }

    pruner = SafeDockerPruner(prune_until_hours=1)
    report = pruner.prune(client, dry_run=False)

    assert report.dry_run is False
    assert report.containers_deleted == ["dead-job"]
    assert report.images_deleted == ["sha256:deadbeef"]
    assert report.space_reclaimed_bytes == 6144

    client.containers.prune.assert_called_once_with(
        filters={"label!": ["autoheal.protected=true"], "until": "1h"}
    )
    client.images.prune.assert_called_once_with(filters={"dangling": True})
    client.volumes.prune.assert_not_called()


def test_pruner_propagates_docker_api_error() -> None:
    client = MagicMock()
    client.containers.prune.side_effect = APIError("prune failed")

    pruner = SafeDockerPruner(prune_until_hours=0)
    with pytest.raises(APIError):
        pruner.prune(client, dry_run=False)
