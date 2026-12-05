#!/usr/bin/env bash
set -euo pipefail

PORT="${PORTAL_PORT:-8080}"
echo "[chaos-logs] Starting bounded demo-log-spammer (json-file max-size=2m, max-file=2)..."
docker compose --profile demo up -d demo-log-spammer
sleep 3
echo "[chaos-logs] Running internal dry-run prune preview via remediation-engine:"
docker exec remediation-engine python -c "import urllib.request; req=urllib.request.Request('http://127.0.0.1:8000/prune?dry_run=true', method='POST'); print(urllib.request.urlopen(req).read().decode())" || true
echo "[chaos-logs] HighDiskIO alerts route remediation=prune_logs to SafeDockerPruner. View history at http://localhost:${PORT}/#history."
