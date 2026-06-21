.PHONY: up down logs shell smoke test ui-logs

COMPOSE ?= docker compose

up:
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=200

shell:
	$(COMPOSE) exec orchestrator bash

ui-logs:
	$(COMPOSE) logs -f ui --tail=200

smoke:
	$(COMPOSE) exec -T orchestrator python /app/scripts/smoke_test.py

test: smoke
