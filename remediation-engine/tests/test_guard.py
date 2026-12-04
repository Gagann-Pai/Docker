"""Tests for CrashLoopGuard backoff, quarantine, persistence, and resets."""

from __future__ import annotations

from pathlib import Path

from app.guard import CrashLoopGuard
from tests.conftest import FakeClock


def test_exponential_backoff_and_quarantine_flow(tmp_path: Path, clock: FakeClock) -> None:
    state_file = tmp_path / "guard.json"
    guard = CrashLoopGuard(
        max_restarts=3,
        window_seconds=300,
        backoff_base_seconds=15,
        backoff_max_seconds=300,
        quarantine_cooldown_seconds=900,
        stable_reset_seconds=600,
        state_file_path=str(state_file),
        time_fn=clock,
    )

    # Attempt 1 allowed
    assert guard.evaluate("crasher").allowed is True
    assert guard.record_restart("crasher") == 15.0

    # Immediate retry blocked by backoff
    blocked = guard.evaluate("crasher")
    assert blocked.allowed is False
    assert blocked.reason == "backoff_active"

    # Advance past 15s backoff -> Attempt 2 allowed (next backoff 30s)
    clock.advance(16)
    assert guard.evaluate("crasher").allowed is True
    assert guard.record_restart("crasher") == 30.0

    # Advance past 30s backoff -> Attempt 3 allowed (next backoff 60s)
    clock.advance(31)
    assert guard.evaluate("crasher").allowed is True
    assert guard.record_restart("crasher") == 60.0

    # Advance past 60s backoff -> Attempt 4 hits max_restarts -> quarantined
    clock.advance(61)
    decision = guard.evaluate("crasher")
    assert decision.allowed is False
    assert decision.reason == "quarantined"
    assert guard.quarantined_count() == 1

    # Persisted state reloads cleanly into a new guard instance
    reloaded = CrashLoopGuard(
        max_restarts=3,
        window_seconds=300,
        backoff_base_seconds=15,
        backoff_max_seconds=300,
        quarantine_cooldown_seconds=900,
        stable_reset_seconds=600,
        state_file_path=str(state_file),
        time_fn=clock,
    )
    assert reloaded.quarantined_count() == 1
    assert reloaded.evaluate("crasher").reason == "quarantined"

    # Cooldown expiry auto-resets quarantine
    clock.advance(901)
    assert reloaded.quarantined_count() == 0
    assert reloaded.evaluate("crasher").allowed is True


def test_stable_resolution_and_uptime_reset(clock: FakeClock) -> None:
    guard = CrashLoopGuard(
        max_restarts=2,
        window_seconds=300,
        backoff_base_seconds=10,
        backoff_max_seconds=60,
        quarantine_cooldown_seconds=900,
        stable_reset_seconds=120,
        time_fn=clock,
    )

    guard.record_restart("web")
    guard.mark_resolved("web")
    clock.advance(125)

    decision = guard.evaluate("web")
    assert decision.allowed is True
    assert guard.get_snapshot() == {}

    # Also reset when container has been running stably for >= stable_reset_seconds
    guard.record_restart("api")
    clock.advance(15)
    assert guard.evaluate("api", container_uptime_seconds=125.0).allowed is True
    assert guard.get_snapshot() == {}


def test_corrupt_state_file_handled_gracefully(tmp_path: Path, clock: FakeClock) -> None:
    bad_file = tmp_path / "corrupt.json"
    bad_file.write_text("{not-valid-json", encoding="utf-8")

    guard = CrashLoopGuard(state_file_path=str(bad_file), time_fn=clock)
    assert guard.quarantined_count() == 0
    assert guard.evaluate("anything").allowed is True


def test_manual_reset(guard: CrashLoopGuard) -> None:
    guard.record_restart("worker")
    assert guard.reset_container("worker") is True
    assert guard.reset_container("worker") is False
