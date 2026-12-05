# Docker Container Monitoring, Alerting & Auto-Remediation System

[![CI](https://github.com/Gagann-Pai/Docker/actions/workflows/ci.yml/badge.svg)](https://github.com/Gagann-Pai/Docker/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12.15-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](docker-compose.yml)

An end-to-end self-healing observability platform for Docker environments—now unified behind a single-entry **Self-Healing Control Center** web portal (`http://localhost:8080`). Rather than juggling separate dashboards and ports, an Nginx gateway serves a zero-build dark-mode Control Center alongside subpath-routed **Grafana**, **Prometheus**, and **Alertmanager**, backed by a guarded **Python FastAPI Auto-Remediation Engine**.

---

## Architecture

```mermaid
flowchart LR
    U["Browser<br/>http://localhost:8080"] --> N["Nginx Portal<br/>(Single Entry Point)"]
    N -->|/| UI["Control Center UI<br/>(HTML/CSS/JS + Chart.js)"]
    N -->|/api/| R["FastAPI Remediation Engine<br/>(Auth + CrashLoopGuard + Chaos)"]
    N -->|/grafana/| G["Grafana<br/>(Embedded Dashboards)"]
    N -->|/prometheus/| P["Prometheus<br/>(TSDB & Alert Rules)"]
    N -->|/alertmanager/| A["Alertmanager<br/>(HTTP Routing)"]

    C["cAdvisor<br/>(Internal Metrics)"] -->|Scrapes| P
    P -->|Queries| G
    P -->|Firing Alerts| A
    A -->|POST /webhook| R
    R -->|Queries| P
    R -->|Queries| A
    R -->|Guarded Docker SDK| D["Docker Daemon<br/>(/var/run/docker.sock)"]
```

See also [docs/architecture.svg](docs/architecture.svg).

---

## Quick Start

```bash
cp .env.example .env
docker compose up -d
```

Open **`http://localhost:8080`** and sign in with `PORTAL_ADMIN_USER` / `PORTAL_ADMIN_PASSWORD` from `.env` (default in `.env.example`: `admin` / `ChangeMe-Portal-Admin-2026!`).

---

## Control Center Pages

- **Login**: Session cookie (`HttpOnly`, `SameSite=Lax`) authentication with sliding-window rate limiting (`429 Retry-After` after repeated failures).
- **Overview**: Clickable KPI cards (Running Containers, Alerts Firing, Remediations 24h, Quarantined), 30-minute Chart.js CPU/Memory trend charts, and recent remediation actions.
- **Containers & Detail View**: Filterable fleet table (state, CPU %, memory %, uptime, `autoheal.enable` / `demo` / `protected` badges). Click any row for per-container 30m charts, alerts, and remediation history.
- **Alerts**: Firing and resolved alerts from Alertmanager with severity and `remediation` labels.
- **Remediation History**: Filterable audit log (`container`, `action`, `result`, search) from the engine.
- **Quarantine**: Tracked CrashLoopGuard containers with a one-click **Release** button.
- **Dashboards**: Provisioned Grafana dashboards (`Docker Container Overview`, `Auto-Remediation`) embedded via iframe with tab switching.
- **Demo Lab**: Interactive chaos triggers (`kill`, `cpu`, `memory`, `crashloop`, `logs`, `clean`) restricted strictly to `demo=true` containers with live target status and execution feed.
- **Settings & About**: `DRY_RUN` indicator, version (`v2.0.0`), CrashLoopGuard parameters, live green/red service health grid, and Prometheus scrape targets.

---

## Service Ports & Network Isolation

By default, **only `${PORTAL_PORT:-8080}` is published** on the host. All backend services (`cadvisor`, `prometheus`, `alertmanager`, `grafana`, `remediation-engine`) communicate exclusively on the internal `monitoring` Docker network (`expose` only).

| Route / Service | URL (Single Entry Point) | Upstream Container |
| :--- | :--- | :--- |
| **Control Center Portal** | `http://localhost:8080/` | `portal` (Nginx `1.27.5-alpine`) |
| **Portal REST API** | `http://localhost:8080/api/` | `remediation-engine:8000` |
| **Grafana** | `http://localhost:8080/grafana/` | `grafana:3000` |
| **Prometheus** | `http://localhost:8080/prometheus/` | `prometheus:9090` |
| **Alertmanager** | `http://localhost:8080/alertmanager/` | `alertmanager:9093` |

For local debugging with direct loopback-only backend ports (`127.0.0.1`), use [docker-compose.debug.yml](docker-compose.debug.yml):

```bash
docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d
# or: make up-debug
```

---

## Configuration

| Variable | Default | Description |
| :--- | :--- | :--- |
| `PORTAL_PORT` | `8080` | Single public host port mapped to `portal` |
| `PORTAL_ADMIN_USER` | `admin` | Portal login username |
| `PORTAL_ADMIN_PASSWORD` | `ChangeMe-Portal-Admin-2026!` | Portal login password (change before production use) |
| `PORTAL_SESSION_SECRET` | *(generated if empty)* | HMAC-SHA256 signing key for `portal_session` cookies |
| `WEBHOOK_SHARED_SECRET` | *(empty)* | Optional `X-Webhook-Secret` header enforced on internal `/webhook` |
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

Trigger chaos scenarios directly from the **Demo Lab** page at `http://localhost:8080/#demo-lab`, or from the CLI:

```bash
make demo              # Starts core stack + portal + bounded demo-nginx
make chaos-kill        # Stops demo-nginx and verifies auto-restart (~55s)
make chaos-cpu         # Starts bounded CPU burner (1.0 CPU, 64 MiB)
make chaos-mem         # Starts bounded memory leaker (128 MiB limit)
make chaos-crashloop   # Starts always-crashing container to demonstrate quarantine
make chaos-logs        # Starts bounded log spammer + internal dry-run prune check
make demo-clean        # Removes demo containers while keeping monitoring running
```

---

## Safety Design

1. **Opt-In Remediation**: Containers are ignored unless explicitly labeled `autoheal.enable=true`.
2. **Monitoring Stack Protection**: `portal`, `cadvisor`, `prometheus`, `alertmanager`, `grafana`, and `remediation-engine` (plus `autoheal.protected=true`) can never be restarted, pruned, or targeted by chaos actions.
3. **Bounded Demo Lab**: `POST /api/chaos/{scenario}` refuses to act on any container lacking `demo=true` (`403 Forbidden`) and enforces strict CPU, memory, and PID limits.
4. **CrashLoop Guard**: Prevents restart loops with exponential backoff and quarantine (`remediation_quarantined_containers`).
5. **Safe Pruning**: `SafeDockerPruner` deletes only stopped non-protected containers older than `PRUNE_UNTIL_HOURS` and dangling images—never running containers, tagged images, or volumes.
6. **Portal Security**: All `/api/*` endpoints (except `/api/login` and `/api/logout`) require a signed `HttpOnly`, `SameSite=Lax` cookie; login attempts are rate-limited; the frontend escapes all rendered values using safe DOM text APIs (no `innerHTML`); `/webhook` remains internal to the Docker network.

---

## Troubleshooting

### Docker Desktop (WSL2) vs. Linux Docker Engine
- **cAdvisor on WSL2**: cAdvisor may emit host root cgroup series (`name=""`) and keep stale series briefly after container recreation. All PromQL rules and portal queries filter `name!=""` and aggregate `by (name)`.
- **`/var/run/docker.sock` Permissions**:
  - On **Docker Desktop WSL2**, `/var/run/docker.sock` is owned by `0:0` (`0660`), so `DOCKER_GID=0` works out of the box for non-root `appuser` (`uid=10001`).
  - On **Linux hosts**, set `DOCKER_GID=$(stat -c '%g' /var/run/docker.sock)` in `.env` before `docker compose up -d`.
- **Grafana iframe login**: `/grafana/` allows same-origin embedding (`GF_SECURITY_ALLOW_EMBEDDING=true`, `GF_SECURITY_COOKIE_SAMESITE=lax`) with the normal Grafana login form intact (`GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD`).

---

## Roadmap

- **Alt 1 — System Diagnostics Tool**: Host-level Linux diagnostics with forensic process snapshots captured prior to remediation.
- **Alt 2 — Backup & Recovery System**: Automated integrity-checked volume/config archives with pre-backup ransomware guardrails.
- **Notification Fan-Out & Multi-Host Support**: Optional Slack/PagerDuty notifications and multi-node agent coordination.

---

## License

Released under the [MIT License](LICENSE).
