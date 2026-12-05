#!/usr/bin/env bash
set -euo pipefail

PORT="${PORTAL_PORT:-8080}"
echo "[chaos-cpu] Starting bounded demo-cpu-burner (1.0 CPU, 64 MiB limit)..."
docker compose --profile demo up -d demo-cpu-burner
echo "[chaos-cpu] Watch HighCPU in Prometheus (http://localhost:${PORT}/prometheus/alerts) and the Control Center (http://localhost:${PORT}/#alerts)."
docker compose --profile demo ps demo-cpu-burner
