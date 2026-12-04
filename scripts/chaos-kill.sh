#!/usr/bin/env bash
set -euo pipefail

PORT="${REMEDIATION_PORT:-8000}"
echo "[chaos-kill] Ensuring demo-nginx is running..."
docker compose --profile demo up -d demo-nginx
sleep 15

echo "[chaos-kill] Stopping demo-nginx to simulate silent container failure..."
docker stop demo-nginx

echo "[chaos-kill] Waiting for ContainerDown alert -> Alertmanager -> Auto-Remediation (up to 90s)..."
for i in $(seq 1 18); do
  status=$(docker inspect -f '{{.State.Status}}' demo-nginx 2>/dev/null || echo "unknown")
  echo "  Check $i/18: demo-nginx status = $status"
  if [ "$status" = "running" ]; then
    echo "[chaos-kill] SUCCESS: demo-nginx was automatically restarted!"
    curl -fsS "http://localhost:${PORT}/history?limit=3" || true
    echo ""
    exit 0
  fi
  sleep 5
done

echo "[chaos-kill] Timed out waiting for auto-restart. Inspecting remediation-engine logs:"
docker logs --tail 20 remediation-engine
exit 1

