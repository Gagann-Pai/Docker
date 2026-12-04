#!/usr/bin/env bash
set -euo pipefail

echo "Stopping and removing demo profile containers..."
docker compose --profile demo stop demo-nginx demo-mem-leaker demo-cpu-burner demo-crashloop demo-log-spammer || true
docker compose --profile demo rm -f demo-nginx demo-mem-leaker demo-cpu-burner demo-crashloop demo-log-spammer || true
echo "Demo containers cleaned up. Core monitoring stack remains running."

