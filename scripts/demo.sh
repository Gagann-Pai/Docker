#!/usr/bin/env bash
set -euo pipefail

echo "Starting core observability stack + healthy demo-nginx..."
docker compose up -d --wait
docker compose --profile demo up -d demo-nginx

echo ""
echo "Stack is running:"
echo "  Grafana:            http://localhost:${GRAFANA_PORT:-3000}"
echo "  Prometheus:         http://localhost:${PROMETHEUS_PORT:-9090}"
echo "  Alertmanager:       http://localhost:${ALERTMANAGER_PORT:-9093}"
echo "  cAdvisor:           http://localhost:${CADVISOR_PORT:-8080}"
echo "  Remediation Engine: http://localhost:${REMEDIATION_PORT:-8000}/health"
echo ""
echo "Run 'make chaos-kill', 'make chaos-cpu', 'make chaos-mem', 'make chaos-crashloop', or 'make chaos-logs' to trigger scenarios."

