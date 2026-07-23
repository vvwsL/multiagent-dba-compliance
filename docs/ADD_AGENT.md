# Как добавить агента (без правок ядра)

Ядро (`artel`) не содержит знаний о конкретных агентах. Добавление агента любого
типа — это три шага и ноль изменений в пакете `artel`.

## 1. Реализовать логику агента

Наследуемся от `BaseAgent` и реализуем единственный метод `handle`. Всё
инфраструктурное (шина, ретраи, DLQ, трейсинг, health/metrics, инъекция
хранилищ и LLM) ядро делает само.

```python
# agents/notifier/main.py
import asyncio
from artel.agent import BaseAgent
from artel.envelope import Envelope

class NotifierAgent(BaseAgent):
    handles = ["notify"]

    async def handle(self, env: Envelope) -> dict:
        summary = env.payload.get("summary", {})
        # self.llm, self.qdrant, self.postgres доступны, если объявлены в uses
        # ... отправить сводку куда нужно ...
        return {"notified": True, "findings": summary.get("total_findings", 0)}

if __name__ == "__main__":
    asyncio.run(NotifierAgent("notifier").run())
```

Доступные из коробки поля `BaseAgent`:
- `self.llm` — LLM-клиент (LiteLLM с failover / оффлайн-mock);
- `self.qdrant` / `self.postgres` — если хранилище указано в `uses`;
- `self.kv` — общий Redis (async) для kv-нужд;
- `self.log` — структурированный логгер с привязанным `trace_id`.

## 2. Описать агента в топологии

`deploy/topology.yaml`:

```yaml
agents:
  notifier:
    handles: [notify]
    uses: []          # какие хранилища нужны
    replicas: 1

flow:
  - { task: parse,    agent: parser }
  - { task: retrieve, agent: rag }
  - { task: execute,  agent: executor }
  - { task: notify,   agent: notifier }   # ← новый шаг
```

## 3. Добавить сервис в compose

`deploy/docker-compose.yml` (наследует общий `*agent-base`):

```yaml
  notifier:
    <<: *agent-base
    command: ["python", "-m", "agents.notifier.main"]
    environment:
      <<: *agent-env
      AGENT_NAME: notifier
```

Готово: `make up`. Контракт агента — только формат `payload` во входном и
выходном конверте; всё остальное берёт на себя ядро.

## Контракт данных между шагами

Coordinator передаёт каждому шагу **накопленный контекст** (слияние выходов
предыдущих шагов) и вливает возвращённый `dict` обратно в контекст. Поэтому
достаточно, чтобы агент читал нужные ключи из `env.payload` и возвращал новые.
