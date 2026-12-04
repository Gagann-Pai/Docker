#!/usr/bin/env bash
set -euo pipefail

echo "[chaos-mem] Starting bounded demo-mem-leaker (128 MiB limit)..."
docker compose --profile demo up -d demo-mem-leaker
echo "[chaos-mem] Memory will climb past 85% to trigger HighMemory; remediation-engine will restart it."
docker compose --profile demo ps demo-mem-leaker

