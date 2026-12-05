#!/usr/bin/env bash
set -euo pipefail

PORT="${PORTAL_PORT:-8080}"
echo "[chaos-crashloop] Starting always-crashing demo-crashloop container..."
docker compose --profile demo up -d demo-crashloop
echo "[chaos-crashloop] Watch CrashLoopGuard restarts & quarantine at http://localhost:${PORT}/#quarantine or 'docker logs -f remediation-engine'."
