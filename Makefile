.PHONY: up down logs ps demo demo-clean chaos-kill chaos-cpu chaos-mem chaos-crashloop chaos-logs lint test validate

up:
	docker compose up -d --wait

down:
	docker compose --profile demo down

logs:
	docker compose logs -f --tail=100

ps:
	docker compose --profile demo ps

demo:
	bash scripts/demo.sh

demo-clean:
	bash scripts/demo-clean.sh

chaos-kill:
	bash scripts/chaos-kill.sh

chaos-cpu:
	bash scripts/chaos-cpu.sh

chaos-mem:
	bash scripts/chaos-mem.sh

chaos-crashloop:
	bash scripts/chaos-crashloop.sh

chaos-logs:
	bash scripts/chaos-logs.sh

validate:
	docker compose --profile demo config --quiet
	docker exec prometheus promtool check rules /etc/prometheus/rules/alerts.yml
	docker exec alertmanager amtool check-config /etc/alertmanager/alertmanager.yml

lint:
	cd remediation-engine && ruff check app tests && ruff format --check app tests

test:
	cd remediation-engine && pytest -v --cov=app --cov-report=term-missing

