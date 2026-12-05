#!/usr/bin/env bash
set -euo pipefail

PORT="${PORTAL_PORT:-8080}"
echo "Starting core observability stack + unified Control Center portal + demo-nginx..."
docker compose up -d --wait
docker compose --profile demo up -d demo-nginx

echo ""
echo "Self-Healing Control Center is running at a single entry point:"
echo "  Portal:       http://localhost:${PORT}"
echo "  Grafana:      http://localhost:${PORT}/grafana/"
echo "  Prometheus:   http://localhost:${PORT}/prometheus/"
echo "  Alertmanager: http://localhost:${PORT}/alertmanager/"
echo ""
echo "Run 'make chaos-kill', 'make chaos-cpu', 'make chaos-mem', 'make chaos-crashloop', or 'make chaos-logs' to trigger scenarios."
