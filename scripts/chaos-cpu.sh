#!/usr/bin/env bash
set -euo pipefail

echo "[chaos-cpu] Starting bounded demo-cpu-burner (1.0 CPU, 64 MiB limit)..."
docker compose --profile demo up -d demo-cpu-burner
echo "[chaos-cpu] Watch HighCPU in Prometheus (http://localhost:${PROMETHEUS_PORT:-9090}/alerts) and Grafana."
docker compose --profile demo ps demo-cpu-burner

