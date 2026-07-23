# Artel — платформа для мультиагентных систем

**Artel** (артель — независимые мастера под общим протоколом) — инфраструктурная
платформа, на которой из независимых агентов-контейнеров собираются
распределённые мультиагентные системы произвольной конфигурации. Ядро не знает
про конкретных агентов: их состав, связи и сценарий описаны декларативно в
`topology.yaml`.

Демонстрационный сценарий (PoC) — **аудит соответствия флота PostgreSQL стандартам
безопасности**: `inventory` перечисляет управляемые серверы → `parser` снимает
настройки и роли с каждого → `rag` сверяет с базой знаний стандартов (вердикт
детерминированный, LLM поясняет) → `executor` строит сводный отчёт с планом
ремедиации → `notifier` сохраняет отчёт. Есть **веб-консоль** и живой трейс в Grafana.

---

## Быстрый старт (одна команда)

```bash
cp deploy/.env.example deploy/.env      # ключи не обязательны: по умолчанию mock-LLM
make up                                 # собрать и поднять всю платформу
```

Без `make` (например, на Windows) — эквивалент одной командой:

```bash
cp deploy/.env.example deploy/.env
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
```

Затем открой **веб-консоль http://localhost:8080/** и нажми «Запустить аудит» —
увидишь прогресс по шагам и отчёт по флоту со статусами соответствия. Либо из терминала:

```bash
make demo             # аудит флота, печатает сводку и отчёт
make chaos-transient  # демо отказоустойчивости: транзиентные сбои → ретраи побеждают
make chaos-permanent  # постоянные сбои → DLQ → job failed (система не виснет)
make kill-parser      # убить агента во время job → timeout-переотправка добьёт
```

Работает без единого ключа и без GPU (LLM=mock, эмбеддинги=hashing — всё локально).

Полезные адреса после `make up`:
- **Веб-консоль** — http://localhost:8080/
- **Coordinator API** — `/topology`, `POST /jobs`, `GET /jobs/{id}`
- **Qdrant** — http://localhost:6333/dashboard

Grafana с живым трейсом job'а через всех агентов — опционально (крупный образ):
`make grafana` (или `docker compose --profile observability up -d`) → http://localhost:3000 → Explore → Tempo.

> Требуется только Docker + Docker Compose. Python-зависимости ставятся внутри образов.

---

## Ключевые свойства

| Свойство | Реализация |
|---|---|
| Единый протокол взаимодействия | `Envelope` (pydantic) поверх Redis Streams через **FastStream** — [`artel/envelope.py`](artel/envelope.py), [`artel/agent.py`](artel/agent.py) |
| Агенты — независимые сервисы | Каждый агент — отдельный контейнер со своим процессом и конфигом ([`deploy/docker-compose.yml`](deploy/docker-compose.yml)) |
| Новый агент не требует правок ядра | Агент = подкласс `BaseAgent` + строка в `topology.yaml`; пакет `artel` не меняется — [`artel/agent.py`](artel/agent.py) |
| Сквозная наблюдаемость | OpenTelemetry + Prometheus через middleware FastStream + structlog; `trace_id` из конверта связывает путь запроса; опциональный контейнер `grafana/otel-lgtm` |
| Общие хранилища по потребности | Redis / Qdrant / Postgres; агент декларирует `uses:` в YAML, ядро инициализирует нужное — [`artel/storage/`](artel/storage/) |
| Встроенная отказоустойчивость | At-least-once (consumer-groups FastStream) + ретраи с бэкоффом + DLQ + идемпотентность; **timeout-переотправка шага координатором** переживает падение агента; healthcheck + restart; LLM-failover (LiteLLM) |
| Конфигурация через YAML/env | Состав агентов, зависимости и сценарий — в [`deploy/topology.yaml`](deploy/topology.yaml), секреты и режимы — в env; без хардкода |
| Контейнеризация, запуск одной командой | `make up` → `docker compose up` |

---

## Архитектура

```
   topology.yaml ──▶ ┌────────────────┐
   (flow, agents)    │   Coordinator  │  ведёт job по шагам flow, копит контекст
                     │  + веб-консоль │
                     └───────┬────────┘
                             │  Envelope  (task → reply_to = coordinator)
   ┌─────────────────────────┴──── Redis Streams (шина + DLQ) ────────────────────────────┐
   │        │            │            │             │                                      │
   ▼        ▼            ▼            ▼             ▼                                      
┌─────────┐┌────────┐┌───────────┐┌──────────┐┌──────────┐
│inventory││ parser ││    rag    ││ executor ││ notifier │   каждый агент — свой контейнер
└─────────┘└────────┘└───────────┘└──────────┘└──────────┘
 перечисл.  снять      сверить со    сводка +    сохранить
 флот       настройки  стандартами  ремедиация  отчёт
            и роли     (Qdrant)

   flow:  inventory → parse → retrieve → execute → notify (optional)
   хранилища по потребности:  Redis (kv/шина) · Qdrant (вектор) · Postgres (реляц.)
   наблюдаемость (опц.):  OTLP → grafana/otel-lgtm (Tempo + Loki + Prometheus + Grafana)
```

Поток одного job: Coordinator берёт `flow` из YAML и ведёт задачу по шагам,
передавая накопленный контекст. Каждый шаг уходит агенту-исполнителю через шину
(`reply_to = coordinator`), результат возвращается координатору, тот переходит к
следующему шагу. Подробнее — [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Гибкость: сценарий задаётся конфигом, не кодом

Состав агентов и порядок шагов — в [`deploy/topology.yaml`](deploy/topology.yaml):

```yaml
agents:
  inventory: { handles: [inventory] }
  parser:    { handles: [parse] }
  rag:       { handles: [retrieve], uses: [qdrant] }
  executor:  { handles: [execute] }
  notifier:  { handles: [notify],   uses: [postgres] }

flow:
  - { task: inventory, agent: inventory }
  - { task: parse,     agent: parser }
  - { task: retrieve,  agent: rag }
  - { task: execute,   agent: executor }
  - { task: notify,    agent: notifier, optional: true }
```

Хотите другой сценарий — переставьте/добавьте шаги, добавьте агента, `make up`.
Ядро не меняется. Как добавить агента с нуля — [`docs/ADD_AGENT.md`](docs/ADD_AGENT.md).

---

## Отказоустойчивость — как показать

```bash
make chaos-transient   # rag временно сбоит → ретраи с бэкоффом побеждают → job done
make chaos-permanent   # executor всегда сбоит → DLQ → job failed, система не виснет
make kill-parser       # убить агента во время job → timeout-переотправка добьёт
make chaos-reset       # вернуть агентов в норму
```
Плюс в каждом обычном прогоне сервер `ghost` из флота недоступен → graceful-финдинг
«unreachable» (обработка недоступной зависимости), а при недоступном LLM-провайдере
LiteLLM падает в mock (failover). Разные типы ошибок — в [ROADMAP](docs/ROADMAP.md) и `scripts/chaos.py`.

Механизмы (все в ядре, агенты о них не знают):
- **at-least-once (consumer-groups FastStream)** — сообщение подтверждается только после обработки;
- **timeout-переотправка шага координатором** — если агент упал и не ответил за `STEP_TIMEOUT`, Coordinator переотправляет шаг (переживает падение агента, не завязано на внутренности брокера);
- **ретраи с бэкоффом → DLQ** — битый вход не блокирует поток;
- **идемпотентность по `Envelope.id` + отбраковка устаревших ответов** — переобработка/дубли не ломают flow;
- **healthcheck + `restart: unless-stopped`** — упавший контейнер поднимается;
- **LLM-failover (LiteLLM `fallbacks`)** — при недоступности модели переключение на следующую, вплоть до mock.

---

## LLM-провайдеры

LLM подключён через **LiteLLM**: модель задаётся строкой `<провайдер>/<модель>`
(`openrouter/…`, `gemini/…`, `mistral/…`, `cerebras/…`, `cohere/…`), ключи — по
стандартным env-именам, failover — параметром `LLM_FALLBACKS`. По умолчанию
`LLM_PROVIDER=mock` — детерминированный оффлайн-клиент, демо работает без ключей.
Код агентов при смене провайдера не меняется. См. [`docs/CONFIG.md`](docs/CONFIG.md).

---

## Тесты и структура

```bash
make test    # юнит-тесты ядра (протокол, роутинг, эмбеддинги, failover) без внешних сервисов
```

```
artel/           ядро: envelope · agent (FastStream) · coordinator · config · observability
artel/llm/        LLM через LiteLLM + оффлайн-mock
artel/storage/    embeddings · qdrant · postgres
agents/           inventory · parser · rag · executor · notifier  (+ compliance_rules)
web/              console.html — веб-консоль (отдаёт coordinator)
deploy/           docker-compose.yml · topology.yaml · Dockerfile · .env.example
db/               seed.sql · seed_legacy.sql (сиды серверов флота)
examples/kb/      база знаний стандартов
docs/             ARCHITECTURE · ADD_AGENT · CONFIG · ROADMAP
```

Дальнейшее развитие (вау-идеи) — [`docs/ROADMAP.md`](docs/ROADMAP.md).
