COMPOSE = docker compose -f deploy/docker-compose.yml --env-file deploy/.env

.PHONY: help up down demo console logs ps kill-parser chaos-transient chaos-permanent chaos-reset test grafana

help:            ## Показать доступные команды
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | \
	awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

deploy/.env:
	cp deploy/.env.example deploy/.env

up: deploy/.env  ## Собрать и поднять всю платформу одной командой
	$(COMPOSE) up -d --build

down:            ## Остановить и удалить всё (с volume)
	$(COMPOSE) down -v

demo:            ## Прогнать аудит флота (inventory→parse→retrieve→execute→notify)
	python scripts/run_job.py

console:         ## Где открыть веб-консоль
	@echo "Веб-консоль: http://localhost:8080/"

logs:            ## Логи всех сервисов (Ctrl-C для выхода)
	$(COMPOSE) logs -f

ps:              ## Статус контейнеров
	$(COMPOSE) ps

kill-parser:     ## Отказоустойчивость: убить parser (timeout-переотправка добьёт job)
	$(COMPOSE) kill parser
	@echo "parser убит. Прогоните 'make demo' — задача переживёт рестарт."

chaos-transient: ## Ошибки: транзиентные сбои rag → ретраи побеждают → done
	python scripts/chaos.py transient

chaos-permanent: ## Ошибки: постоянные сбои executor → DLQ → job failed (graceful)
	python scripts/chaos.py permanent

chaos-reset:     ## Вернуть агентов в норму после chaos
	python scripts/chaos.py reset

grafana:         ## Поднять Grafana+Tempo (otel-lgtm) для трейсов (крупный образ ~1ГБ)
	$(COMPOSE) --profile observability up -d lgtm
	@echo "Для трейсов задайте OTEL_EXPORTER_OTLP_ENDPOINT=http://lgtm:4317 в deploy/.env и 'make up'."
	@echo "Grafana: http://localhost:3000  → Explore → Tempo (service.name=coordinator/parser/rag/...)"

test:            ## Юнит-тесты ядра (без внешних сервисов)
	python -m pytest -q
