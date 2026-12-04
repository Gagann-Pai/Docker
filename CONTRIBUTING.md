# Contributing

Thank you for contributing to the **Docker Container Monitoring, Alerting & Auto-Remediation System**.

## Development Workflow

1. Branch from `main` using a descriptive branch name (for example `feature/my-change` or `fix/my-bugfix`).
2. Follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
3. Keep Docker image tags and Python package versions pinned (no `:latest` tags).

## Local Validation

```bash
cp .env.example .env
make validate   # Validates docker-compose.yml, alerts.yml (promtool), and alertmanager.yml (amtool)
make lint       # Runs ruff check and ruff format --check
make test       # Runs pytest with coverage (>=80% required)
```

Or run `ruff` and `pytest` inside a clean Python 3.12 container:

```bash
docker run --rm -v "$PWD/remediation-engine:/work" -w /work python:3.12.15-slim \
  sh -c "pip install -q -r requirements-dev.txt && ruff check app tests && ruff format --check app tests && pytest -v --cov=app"
```

