#!/usr/bin/env bash
set -euo pipefail

PORT="${PORTAL_PORT:-8080}"
echo "[chaos-mem] Starting bounded demo-mem-leaker (128 MiB limit)..."
docker compose --profile demo up -d demo-mem-leaker
echo "[chaos-mem] Memory will climb past 85% to trigger HighMemory; watch http://localhost:${PORT}/#containers."
docker compose --profile demo ps demo-mem-leaker
