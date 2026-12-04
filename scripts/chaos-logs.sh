#!/usr/bin/env bash
set -euo pipefail

PORT="${REMEDIATION_PORT:-8000}"
echo "[chaos-logs] Starting bounded demo-log-spammer (json-file max-size=2m, max-file=2)..."
docker compose --profile demo up -d demo-log-spammer
sleep 3
echo "[chaos-logs] Triggering dry-run prune preview via remediation-engine:"
curl -fsS -X POST "http://localhost:${PORT}/prune?dry_run=true" || true
echo ""
echo "[chaos-logs] HighDiskIO alerts route remediation=prune_logs to SafeDockerPruner."

