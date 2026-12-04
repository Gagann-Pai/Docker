# Docker Container Monitoring, Alerting & Auto-Remediation System

[![CI](https://github.com/Gagann-Pai/Docker/actions/workflows/ci.yml/badge.svg)](https://github.com/Gagann-Pai/Docker/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12.15-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](docker-compose.yml)

An end-to-end self-healing observability pipeline for Docker environments that eliminates silent container failures, resource exhaustion, and high MTTR. Instead of stopping at passive dashboards or human alert fatigue, **cAdvisor**, **Prometheus**, and **Alertmanager** continuously monitor container health and route actionable alerts to a guarded **Python FastAPI Auto-Remediation Engine** that executes safe, bounded recovery actions directly against the Docker Engine API.

---

## Architecture

```mermaid
flowchart LR
    C["cAdvisor<br/>(Metric Extraction)"] -->|Scrapes /metrics| P["Prometheus<br/>(TSDB & Alert Rules)"]
    P -->|Visualizes| G["Grafana<br/>(Provisioned Dashboards)"]
    P -->|Firing & Resolved Alerts| A["Alertmanager<br/>(HTTP Routing)"]
    A -->|POST /webhook| R["Python FastAPI<br/>(Auto-Remediation Engine)"]
    R -->|Scrapes /metrics| P
    R -->|Guarded Docker SDK| D["Docker Daemon<br/>(/var/run/docker.sock)"]
```

See also the vector diagram in [docs/architecture.svg](docs/architecture.svg).

---

## Features

- **Real-Time Container Telemetry**: Continuous CPU, memory working set vs. limit, network I/O, filesystem I/O, and container freshness metrics via `ghcr.io/google/cadvisor:v0.61.1`.
- **Provisioned Grafana Dashboards (As Code)**: Two dark-themed dashboards provisioned automatically on startup—**Docker Container Overview** and **Auto-Remediation**—with zero manual clicking.
- **Automated Alerting Pipeline**: Prometheus rules (`ContainerDown`, `HighCPU`, `HighMemory`, `ContainerOOMOrRestart`, `HighDiskIO`) routed through Alertmanager with `send_resolved: true`.
- **Guarded Auto-Remediation Engine**:
  - Opt-in only (`autoheal.enable=true` label required).
  - Hardcoded + label-based protection for the monitoring stack itself.
  - `DRY_RUN` mode for safe staging verification.
  - Structured JSON logging with per-webhook `correlation_id`.
- **CrashLoopBackOff Guard**: Sliding-window restart limit (`MAX_RESTARTS`), exponential backoff, automatic quarantine state (`remediation_quarantined_containers`), JSON state persistence, and cooldown / stability auto-reset.
- **Safe Log & Resource Pruning**: `json-file` log rotation (`max-size` / `max-file`) across all services plus `SafeDockerPruner` for stopped non-protected containers and dangling images only (never touches volumes or running containers).
- **Bounded Chaos & Demo Suite**: Five resource-capped demo targets behind `--profile demo` with `Makefile` and `scripts/*.sh` chaos drills.

---

## Quick Start

```bash
git clone https://github.com/Gagann-Pai/Docker.git && cd Docker
cp .env.example .env
docker compose up -d
```

Wait ~20–30 seconds for healthchecks to pass, then open **Grafana** at `http://localhost:3000` (default credentials in `.env`).

---

## Service Ports

All host ports are configurable in `.env`:

| Service | Default Port | Env Variable | Purpose |
| :--- | :--- | :--- | :--- |
| **Grafana** | `3000` | `GRAFANA_PORT` | Dashboards (`Docker Container Overview`, `Auto-Remediation`) |
| **cAdvisor** | `8080` | `CADVISOR_PORT` | Container cgroup & resource metrics UI / `/metrics` |
| **Prometheus** | `9090` | `PROMETHEUS_PORT` | TSDB, PromQL explorer, targets, alert rules |
| **Alertmanager** | `9093` | `ALERTMANAGER_PORT` | Alert grouping, routing, and webhook delivery |
| **Remediation Engine** | `8000` | `REMEDIATION_PORT` | FastAPI endpoints (`/webhook`, `/health`, `/metrics`, `/history`, `/quarantine`, `/prune`) |

---

## Configuration

| Variable | Default | Description |
| :--- | :--- | :--- |
| `CADVISOR_PORT` | `8080` | Host port mapped to cAdvisor |
| `PROMETHEUS_PORT` | `9090` | Host port mapped to Prometheus |
| `ALERTMANAGER_PORT` | `9093` | Host port mapped to Alertmanager |
| `GRAFANA_PORT` | `3000` | Host port mapped to Grafana |
| `REMEDIATION_PORT` | `8000` | Host port mapped to Remediation Engine |
| `PROMETHEUS_RETENTION_TIME` | `15d` | Prometheus TSDB retention window |
| `GRAFANA_ADMIN_USER` | `admin` | Grafana admin username |
| `GRAFANA_ADMIN_PASSWORD` | `changeme-grafana-admin` | Grafana admin password |
| `LOG_LEVEL` | `INFO` | Engine JSON log verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `DRY_RUN` | `false` | If `true`, simulate restarts and prunes without mutating Docker |
| `AUTOHEAL_LABEL` | `autoheal.enable` | Container label required (`=true`) for remediation |
| `DOCKER_GID` | `0` | Host group ID owning `/var/run/docker.sock` (`0` on WSL2, `stat -c '%g' /var/run/docker.sock` on Linux) |
| `MAX_RESTARTS` | `3` | Maximum restarts allowed per container within `RESTART_WINDOW_SECONDS` |
| `RESTART_WINDOW_SECONDS` | `300` | Sliding window for counting restarts |
| `BACKOFF_BASE_SECONDS` | `15` | Initial exponential backoff delay after first restart |
| `BACKOFF_MAX_SECONDS` | `300` | Maximum exponential backoff delay cap |
| `QUARANTINE_COOLDOWN_SECONDS` | `900` | Auto-reset cooldown after a container is quarantined |
| `STABLE_RESET_SECONDS` | `600` | Auto-reset window once a container stays healthy/running |
| `STATE_FILE_PATH` | `/data/guard_state.json` | Persistent JSON state path inside `remediation_data` volume |
| `PRUNE_UNTIL_HOURS` | `1` | Minimum stopped container age (`Nh`) eligible for pruning (`0` disables age filter) |

---

## Demo Walkthrough

All intentionally faulty workloads live behind Docker Compose profile `demo` and enforce strict CPU, memory, and PID limits so they cannot destabilize the host:

```bash
# 1. Start core stack + healthy demo-nginx
make demo

# 2. Simulate silent failure (stops demo-nginx; engine auto-restarts it within ~60s)
make chaos-kill

# 3. Trigger bounded CPU, memory, crashloop quarantine, or log-spam drills
make chaos-cpu
make chaos-mem
make chaos-crashloop
make chaos-logs

# 4. Remove all demo containers while keeping the monitoring stack running
make demo-clean
```

---

## Safety Design

1. **Opt-In Only**: Containers are ignored unless explicitly labeled `autoheal.enable=true`.
2. **Protected Monitoring Stack**: `cadvisor`, `prometheus`, `alertmanager`, `grafana`, and `remediation-engine`—as well as any container with `autoheal.protected=true` or matching compose service names—are never restarted or pruned, even if mislabeled with `autoheal.enable=true`.
3. **CrashLoop Guard**: Prevents infinite restart loops by enforcing exponential backoff and transitioning repeat offenders into a `quarantined` state (`remediation_quarantined_containers`).
4. **What Safe Pruning Deletes (and Does Not Delete)**:
   - **Deleted**: Stopped/exited non-protected containers older than `PRUNE_UNTIL_HOURS`, plus dangling (`untagged`) images.
   - **Never Deleted**: Running containers, tagged images, protected monitoring containers, or **any Docker volumes** (`volumes.prune()` is never called).
   - **Log Rotation**: All Compose services configure `json-file` with `max-size: "10m"` and `max-file: "3"` (`2m` / `2` on `demo-log-spammer`).

---

## Troubleshooting

### Docker Desktop (WSL2) vs. Linux Docker Engine
- **cAdvisor behavior on Docker Desktop WSL2**: On WSL2, cAdvisor may emit both host root cgroup series (`name=""`) and stale entries for recently recreated containers for a few minutes. All PromQL expressions in [alerts.yml](prometheus/rules/alerts.yml) and the Grafana dashboards filter `name!=""` and aggregate `by (name)` (`max by (name)` for `container_last_seen`) to prevent false alerts.
- **`/var/run/docker.sock` Permissions**:
  - On **Docker Desktop WSL2**, `/var/run/docker.sock` inside Linux containers is typically owned by `root:root` (`0:0`, mode `0660`), so the default `DOCKER_GID=0` allows the non-root `appuser` (`uid=10001`) to connect via `group_add`.
  - On **Linux hosts**, `/var/run/docker.sock` is usually owned by the `docker` group (for example GID `998` or `999`). Set `DOCKER_GID=$(stat -c '%g' /var/run/docker.sock)` in `.env` before running `docker compose up -d`.
- **Missing cAdvisor container `name` labels**: Ensure cAdvisor has `/var/run:/var/run:ro`, `/var/lib/docker/:/var/lib/docker:ro`, and `privileged: true` so it can resolve container metadata from the Docker runtime.

---

## Roadmap

Future enhancements aligned with the project proposal:
- **Alt 1 — System Diagnostics Tool**: Host-level Linux diagnostics (CPU, RAM, disk, systemd services) with forensic process snapshots captured prior to remediation.
- **Alt 2 — Backup & Recovery System**: Automated integrity-checked volume/config archives with pre-backup ransomware guardrails and audit trails.
- **Notification Fan-Out & Multi-Host Support**: Optional Slack/Discord/PagerDuty notifications alongside remediation webhooks and multi-node agent coordination.

---

## License

Released under the [MIT License](LICENSE).
