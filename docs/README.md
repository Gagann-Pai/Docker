# Documentation & Screenshots

## Architecture Diagram
- [architecture.svg](architecture.svg)

## Capturing Dashboard & Alert Screenshots

Once the stack is running (`make demo`), open these URLs to capture screenshots for portfolio presentations:

1. **Docker Container Overview Dashboard**: `http://localhost:3000/d/docker-container-overview/docker-container-overview`
   - Save as `docs/screenshot-container-overview.png`
2. **Auto-Remediation Dashboard**: `http://localhost:3000/d/auto-remediation/auto-remediation`
   - Run `make chaos-kill` and `make chaos-crashloop` first so charts show live recovery and quarantine events.
   - Save as `docs/screenshot-auto-remediation.png`
3. **Prometheus Alerts & Targets**: `http://localhost:9090/alerts` and `http://localhost:9090/targets`
   - Save as `docs/screenshot-prometheus-alerts.png`
4. **Alertmanager UI**: `http://localhost:9093`
   - Save as `docs/screenshot-alertmanager.png`

