# Security Policy & Docker Socket Risk Analysis

## Why `/var/run/docker.sock` Is Sensitive

The `remediation-engine` service mounts `/var/run/docker.sock` so it can inspect container labels/states, restart opted-in containers, and prune stopped containers and dangling images via the Docker Engine API.

Granting access to `/var/run/docker.sock` is effectively equivalent to root-level control over the Docker daemon on the host: any process that can issue arbitrary Docker API requests could start privileged containers or mount host paths.

## Implemented Mitigations

1. **Least-Privilege Process User**: The `remediation-engine` container runs as non-root `appuser` (`uid=10001`, `gid=10001`) rather than `root`. Socket access is granted solely via `group_add: ["${DOCKER_GID:-0}"]`.
2. **Strict Opt-In Model**: Remediation only acts on containers carrying `autoheal.enable=true`. Unlabeled containers are ignored.
3. **Monitoring Stack Protection**: Hardcoded protection (`cadvisor`, `prometheus`, `alertmanager`, `grafana`, `remediation-engine`) plus compose service and `autoheal.protected=true` label checks ensure the monitoring pipeline cannot target itself.
4. **No Arbitrary Command Execution**: The engine exposes only fixed, typed actions (`restart`, `prune_logs`) triggered by validated Alertmanager v4 Pydantic schemas—it never exposes `docker exec`, `docker run`, or shell passthroughs.
5. **No Volume Deletion**: `SafeDockerPruner` never invokes `volumes.prune()` and never removes running containers or tagged images.
6. **CrashLoopBackOff Guard & `DRY_RUN` Mode**: Bounds maximum restarts per window with exponential backoff and quarantine, and supports `DRY_RUN=true` for zero-mutation verification.
7. **Network Isolation**: All services communicate on a dedicated bridge network (`monitoring`), and the webhook endpoint is intended for internal Alertmanager delivery rather than public internet exposure.

## Operational Recommendations

- Change `GRAFANA_ADMIN_PASSWORD` in `.env` before deploying outside local development.
- Do not expose port `8000` (`/webhook`, `/prune`, `/quarantine/*/reset`) to untrusted networks; place behind a reverse proxy with authentication or restrict to `127.0.0.1` if needed.
- On Linux hosts, set `DOCKER_GID=$(stat -c '%g' /var/run/docker.sock)` in `.env` instead of using `0`.

