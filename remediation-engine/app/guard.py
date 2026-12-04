"""CrashLoopBackOff-style guard with exponential backoff and quarantine state."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)


@dataclass
class ContainerGuardState:
    """Tracked restart and quarantine state for a single container."""

    restart_timestamps: list[float] = field(default_factory=list)
    last_attempt_at: float | None = None
    backoff_until: float | None = None
    quarantined_at: float | None = None
    last_healthy_since: float | None = None


@dataclass(frozen=True)
class GuardDecision:
    """Outcome of evaluating whether a container may be restarted."""

    allowed: bool
    reason: str
    detail: str
    retry_after_seconds: float = 0.0


class CrashLoopGuard:
    """Thread-safe restart rate limiter with exponential backoff and quarantine."""

    def __init__(
        self,
        max_restarts: int = 3,
        window_seconds: int = 300,
        backoff_base_seconds: int = 15,
        backoff_max_seconds: int = 300,
        quarantine_cooldown_seconds: int = 900,
        stable_reset_seconds: int = 600,
        state_file_path: str | None = None,
        time_fn: Callable[[], float] = time.time,
    ) -> None:
        self.max_restarts = max_restarts
        self.window_seconds = window_seconds
        self.backoff_base_seconds = backoff_base_seconds
        self.backoff_max_seconds = backoff_max_seconds
        self.quarantine_cooldown_seconds = quarantine_cooldown_seconds
        self.stable_reset_seconds = stable_reset_seconds
        self.state_file_path = Path(state_file_path) if state_file_path else None
        self._time_fn = time_fn
        self._lock = threading.Lock()
        self._states: dict[str, ContainerGuardState] = {}
        self._load_state()

    def _load_state(self) -> None:
        if self.state_file_path is None or not self.state_file_path.exists():
            return
        try:
            raw = json.loads(self.state_file_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for name, data in raw.items():
                    if isinstance(data, dict):
                        self._states[name] = ContainerGuardState(
                            restart_timestamps=[
                                float(ts) for ts in data.get("restart_timestamps", [])
                            ],
                            last_attempt_at=data.get("last_attempt_at"),
                            backoff_until=data.get("backoff_until"),
                            quarantined_at=data.get("quarantined_at"),
                            last_healthy_since=data.get("last_healthy_since"),
                        )
        except (OSError, ValueError, TypeError) as exc:
            logger.warning(
                "Failed to load guard state file; starting fresh",
                extra={"state_file": str(self.state_file_path), "error": str(exc)},
            )

    def _save_state(self) -> None:
        if self.state_file_path is None:
            return
        try:
            self.state_file_path.parent.mkdir(parents=True, exist_ok=True)
            serialized = {name: asdict(st) for name, st in self._states.items()}
            tmp_path = self.state_file_path.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(serialized, indent=2), encoding="utf-8")
            os.replace(tmp_path, self.state_file_path)
        except OSError as exc:
            logger.warning(
                "Failed to persist guard state file",
                extra={"state_file": str(self.state_file_path), "error": str(exc)},
            )

    def _get_or_create(self, container: str) -> ContainerGuardState:
        if container not in self._states:
            self._states[container] = ContainerGuardState()
        return self._states[container]

    def _prune_window(self, state: ContainerGuardState, now: float) -> None:
        cutoff = now - self.window_seconds
        state.restart_timestamps = [ts for ts in state.restart_timestamps if ts >= cutoff]

    def _reset_container_state(self, container: str, reason: str) -> None:
        self._states.pop(container, None)
        logger.info(
            "Resetting crashloop guard state for container",
            extra={"container": container, "reset_reason": reason},
        )

    def _maybe_auto_reset(
        self,
        container: str,
        state: ContainerGuardState,
        now: float,
        container_uptime_seconds: float | None = None,
    ) -> bool:
        if (
            container_uptime_seconds is not None
            and container_uptime_seconds >= self.stable_reset_seconds
        ):
            self._reset_container_state(container, "container_stable_uptime")
            return True

        if (
            state.last_healthy_since is not None
            and (now - state.last_healthy_since) >= self.stable_reset_seconds
        ):
            self._reset_container_state(container, "stable_resolved_period")
            return True

        if (
            state.quarantined_at is not None
            and (now - state.quarantined_at) >= self.quarantine_cooldown_seconds
        ):
            self._reset_container_state(container, "quarantine_cooldown_expired")
            return True

        return False

    def evaluate(
        self,
        container: str,
        container_uptime_seconds: float | None = None,
    ) -> GuardDecision:
        """Determine whether a restart attempt is permitted for ``container``."""
        with self._lock:
            now = self._time_fn()
            state = self._states.get(container)
            if state is None:
                return GuardDecision(
                    allowed=True,
                    reason="allowed",
                    detail="No recent restarts recorded",
                )

            if self._maybe_auto_reset(container, state, now, container_uptime_seconds):
                self._save_state()
                return GuardDecision(
                    allowed=True,
                    reason="allowed",
                    detail="Guard state auto-reset after cooldown or stability period",
                )

            self._prune_window(state, now)

            if state.quarantined_at is not None:
                elapsed = now - state.quarantined_at
                remaining = max(0.0, self.quarantine_cooldown_seconds - elapsed)
                return GuardDecision(
                    allowed=False,
                    reason="quarantined",
                    detail=(
                        f"Container '{container}' is quarantined "
                        f"(cooldown remaining: {remaining:.0f}s)"
                    ),
                    retry_after_seconds=remaining,
                )

            if state.backoff_until is not None and now < state.backoff_until:
                remaining = state.backoff_until - now
                return GuardDecision(
                    allowed=False,
                    reason="backoff_active",
                    detail=(
                        f"Exponential backoff active for '{container}' ({remaining:.1f}s remaining)"
                    ),
                    retry_after_seconds=remaining,
                )

            if len(state.restart_timestamps) >= self.max_restarts:
                state.quarantined_at = now
                state.backoff_until = None
                self._save_state()
                logger.error(
                    "Container quarantined after exceeding max restarts in window",
                    extra={
                        "container": container,
                        "max_restarts": self.max_restarts,
                        "window_seconds": self.window_seconds,
                        "cooldown_seconds": self.quarantine_cooldown_seconds,
                    },
                )
                return GuardDecision(
                    allowed=False,
                    reason="quarantined",
                    detail=(
                        f"Container '{container}' quarantined after {self.max_restarts} "
                        f"restarts within {self.window_seconds}s"
                    ),
                    retry_after_seconds=float(self.quarantine_cooldown_seconds),
                )

            return GuardDecision(
                allowed=True,
                reason="allowed",
                detail=(
                    f"Restart attempt {len(state.restart_timestamps) + 1}/{self.max_restarts} "
                    f"permitted"
                ),
            )

    def record_restart(self, container: str) -> float:
        """Record a restart attempt and return the computed backoff delay in seconds."""
        with self._lock:
            now = self._time_fn()
            state = self._get_or_create(container)
            self._prune_window(state, now)
            state.restart_timestamps.append(now)
            state.last_attempt_at = now
            state.last_healthy_since = None

            attempt_index = max(0, len(state.restart_timestamps) - 1)
            backoff = float(
                min(
                    self.backoff_max_seconds,
                    self.backoff_base_seconds * (2**attempt_index),
                )
            )
            state.backoff_until = now + backoff
            self._save_state()
            return backoff

    def mark_resolved(self, container: str) -> None:
        """Note that an alert for ``container`` resolved so stability reset can track it."""
        with self._lock:
            state = self._states.get(container)
            if state is None:
                return
            if state.last_healthy_since is None:
                state.last_healthy_since = self._time_fn()
                self._save_state()

    def reset_container(self, container: str) -> bool:
        """Manually clear guard/quarantine state for ``container``."""
        with self._lock:
            existed = container in self._states
            if existed:
                self._reset_container_state(container, "manual_reset")
                self._save_state()
            return existed

    def quarantined_count(self) -> int:
        """Return the number of currently quarantined containers (pruning expired cooldowns)."""
        with self._lock:
            now = self._time_fn()
            expired: list[str] = []
            for name, state in self._states.items():
                if (
                    state.quarantined_at is not None
                    and (now - state.quarantined_at) >= self.quarantine_cooldown_seconds
                ):
                    expired.append(name)
            for name in expired:
                self._reset_container_state(name, "quarantine_cooldown_expired")
            if expired:
                self._save_state()
            return sum(1 for st in self._states.values() if st.quarantined_at is not None)

    def get_snapshot(self) -> dict[str, dict[str, Any]]:
        """Return a JSON-serializable snapshot of all tracked container states."""
        with self._lock:
            now = self._time_fn()
            snapshot: dict[str, dict[str, Any]] = {}
            for name, st in self._states.items():
                self._prune_window(st, now)
                snapshot[name] = {
                    "restarts_in_window": len(st.restart_timestamps),
                    "max_restarts": self.max_restarts,
                    "quarantined": st.quarantined_at is not None,
                    "quarantined_at": st.quarantined_at,
                    "backoff_remaining_seconds": (
                        round(max(0.0, st.backoff_until - now), 2)
                        if st.backoff_until is not None
                        else 0.0
                    ),
                }
            return snapshot
