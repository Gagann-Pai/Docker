# Security Policy & Docker Socket Risk Analysis

## Why `/var/run/docker.sock` Is Sensitive

The `remediation-engine` service mounts `/var/run/docker.sock` so it can inspect container labels/states, restart opted-in containers, manage `demo=true` test targets, and prune stopped containers and dangling images via the Docker Engine API.

Granting access to `/var/run/docker.sock` is effectively equivalent to root-level control over the Docker daemon on the host: any process that can issue arbitrary Docker API requests could start privileged containers or mount host paths.

## Implemented Mitigations

1. **Single Public Entry Point & Network Isolation**: Only the `portal` Nginx container publishes a host port (`${PORTAL_PORT:-8080}`) by default. `cadvisor`, `prometheus`, `alertmanager`, `grafana`, and `remediation-engine` bind only to the internal `monitoring` Docker network (`expose` only).
2. **Authenticated Portal API & Rate Limiting**: Every `/api/*` route (except `/api/login` and `/api/logout`) requires a valid HMAC-SHA256 signed `HttpOnly`, `SameSite=Lax` cookie (`portal_session`). Passwords are verified with PBKDF2-HMAC-SHA256 and constant-time `hmac.compare_digest`; failed logins are rate-limited (`429 Too Many Requests`).
3. **Internal-Only Alertmanager Webhook**: `/webhook` is not proxied by the Nginx portal and stays reachable only on the internal Docker network (plus optional `WEBHOOK_SHARED_SECRET` / `X-Webhook-Secret` header validation).
4. **Least-Privilege Process User**: `remediation-engine` runs as non-root `appuser` (`uid=10001`, `gid=10001`) with socket access granted via `group_add: ["${DOCKER_GID:-0}"]`.
5. **Strict Opt-In & Monitoring Stack Protection**: Remediation acts only on `autoheal.enable=true` containers; chaos drills act only on `demo=true` containers with strict CPU/memory/PID caps. Monitoring stack containers (`portal`, `cadvisor`, `prometheus`, `alertmanager`, `grafana`, `remediation-engine`, and `autoheal.protected=true`) can never be targeted.
6. **XSS Prevention & Secret Hygiene**: The Control Center UI renders all API strings with `textContent` (never `innerHTML`), and no passwords or session secrets are ever logged or returned in API responses.
7. **No Volume Deletion & Bounded Restarts**: `SafeDockerPruner` never invokes `volumes.prune()`, and `CrashLoopGuard` enforces exponential backoff and quarantine.

## Operational Recommendations

- Replace `PORTAL_ADMIN_PASSWORD`, `PORTAL_SESSION_SECRET`, and `GRAFANA_ADMIN_PASSWORD` in `.env` before deploying beyond local development.
- Terminate TLS at a reverse proxy or load balancer in front of `portal` if exposing over a network, and set `PORTAL_COOKIE_SECURE=true`.
- On Linux hosts, set `DOCKER_GID=$(stat -c '%g' /var/run/docker.sock)` in `.env` instead of using `0`.
