#!/usr/bin/env bash
set -euo pipefail

PORT="${REMEDIATION_PORT:-8000}"
echo "[chaos-crashloop] Starting always-crashing demo-crashloop container..."
docker compose --profile demo up -d demo-crashloop
echo "[chaos-crashloop] Current quarantine state:"
curl -fsS "http://localhost:${PORT}/quarantine" || true
echo ""
echo "[chaos-crashloop] Watch 'docker logs -f remediation-engine' as CrashLoopGuard restarts up to MAX_RESTARTS then quarantines it."

