# Конфигурация

Всё поведение задаётся через `topology.yaml` (структура системы) и `env`
(секреты, выбор провайдеров, режимы). Хардкода нет.

## topology.yaml

| Поле | Назначение |
|---|---|
| `servers[]` | Управляемый флот СУБД: `{name, dsn}` — что аудирует система |
| `agents.<name>.handles` | Логические шаги (`task`), которые обрабатывает агент |
| `agents.<name>.uses` | Какие хранилища инициализировать для агента (`qdrant`/`postgres`) |
| `flow[]` | Упорядоченный список шагов `{task, agent, optional?}` |

Значения вида `${ENV:-default}` в YAML раскрываются из окружения при загрузке.

`optional: true` у шага — ошибка шага не валит job (graceful-деградация).

## Переменные окружения

| Переменная | Значение по умолчанию | Назначение |
|---|---|---|
| `LLM_PROVIDER` | `mock` | `mock` (оффлайн, без ключей) или `litellm` (реальные модели) |
| `LLM_MODEL` | `openrouter/meta-llama/llama-3.3-70b-instruct` | Модель в формате LiteLLM `<провайдер>/<модель>` |
| `LLM_FALLBACKS` | — | Запасные модели через запятую (failover) |
| `OPENROUTER_API_KEY` … `COHERE_API_KEY` | — | Ключи провайдеров (LiteLLM читает по стандартным именам) |
| `EMBEDDER` | `hashing` | `hashing` (offline) или `fastembed` (ONNX) |
| `APPLY` | `false` | Executor применяет `ALTER SYSTEM` к sandbox-Postgres |
| `MAX_ATTEMPTS` | `3` | Число попыток обработки внутри агента до DLQ |
| `RETRY_BACKOFF` | `0.5` | Базовый бэкофф (сек) между попытками |
| `STEP_TIMEOUT` | `30` | Сек без ответа агента → координатор переотправляет шаг |
| `MAX_REDISPATCH` | `3` | Сколько раз переотправлять шаг до пометки job `failed` |
| `FAIL_RATE` | `0` | Демо-инъекция сбоев: вероятность ошибки на вызов `handle` |
| `FAIL_MODE` | `transient` | `transient` (ретрай побеждает) или `permanent` (уходит в DLQ) |
| `REDIS_URL` / `QDRANT_URL` / `POSTGRES_DSN` | адреса compose | Хранилища |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://lgtm:4317` | Приёмник телеметрии (пусто = трейсинг выкл.) |

## Смена LLM без правок кода

```bash
# в deploy/.env
LLM_PROVIDER=litellm
LLM_MODEL=openrouter/meta-llama/llama-3.3-70b-instruct
LLM_FALLBACKS=gemini/gemini-1.5-flash,mistral/mistral-small-latest
OPENROUTER_API_KEY=sk-or-...
```
`make up` — агенты подхватят модель. При сбое основной LiteLLM переключается на
`LLM_FALLBACKS` по порядку; если всё недоступно — деградация в оффлайн-`mock`.
`LLM_PROVIDER=mock` (по умолчанию) — полностью локально, без ключей.
