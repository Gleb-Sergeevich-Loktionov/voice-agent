# voice-agent

Qualify leads in outbound voice calls and deliver structured results over signed webhooks.

[![CI](https://github.com/Gleb-Sergeevich-Loktionov/voice-agent/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/Gleb-Sergeevich-Loktionov/voice-agent/actions/workflows/ci.yml) ![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square) ![License MIT](https://img.shields.io/badge/License-MIT-555555?style=flat-square) ![FastAPI async](https://img.shields.io/badge/FastAPI-async-009688?style=flat-square) ![OpenAI Realtime](https://img.shields.io/badge/OpenAI-Realtime-333333?style=flat-square) ![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-4169E1?style=flat-square)

## Key Engineering Highlights

- FastAPI serves a Jinja2 operator UI and an authenticated call API. Sessions use JWTs via cookie or bearer token.
- `CallOrchestrator` queues requests with `asyncio.Queue` and protects state transitions and result writes with per-call locks.
- The service pairs OpenAI Realtime with SIP in real mode and uses mock telephony and a mock voice engine with a WebSocket client in mock mode.
- The asyncpg repository enforces `UNIQUE(idempotency_key)` on call requests. The schema includes three application tables plus a migration ledger.
- `call.completed` webhooks are signed with HMAC-SHA256 and retried twice by default. CI runs 46 pytest tests covering the mock call flow and API.

## Architecture

```mermaid
flowchart LR
    UI["Jinja2 operator UI"] --> API["FastAPI / JWT session or bearer auth"]
    API --> Submit["CallOrchestrator / submit request"]
    Submit -->|deduplicate and persist| Repo["Repository / asyncpg or in-memory"]
    Repo <--> DB["PostgreSQL / UNIQUE idempotency_key"]
    Submit -->|new request only| Queue["asyncio.Queue"]
    Queue --> Worker["CallOrchestrator worker / per-call lock and state machine"]
    Worker <--> Voice["VoiceEngine / OpenAI Realtime or mock"]
    Worker <--> Tel["Telephony adapter / SIP or mock"]
    Tel <-->|mock mode| WS["Authenticated mock WebSocket"]
    WS <--> UI
    Worker -->|persist status and results| Repo
    Worker -->|call.completed| Hook["Webhook sender / HMAC-SHA256 and retries"]
```

The core orchestration lives in `app/core`, the PostgreSQL adapter in `app/db`, and the API, UI, and mock WebSocket bridge in `app/api`. The voice engine and telephony adapters are separate interfaces.

Система совершает исходящий звонок (по кнопке в кабинете или `POST /api/v1/calls`),
ведёт русский голосовой диалог через OpenAI Realtime API (speech-to-speech, SIP),
использует контекст лида (никогда не переспрашивает известное), сохраняет результат
(транскрипция, резюме, структурированные поля, статус, длительность, причина
завершения) и шлёт подписанный HMAC-SHA256 webhook на `callback_url`.

> **Режимы работы:** боевой SIP-транк и OpenAI Realtime API требуют внешних учётных
> данных (`OPENAI_API_KEY`, `SIP_*`) и сетевого доступа с VPS. Локальная разработка и
> автоматические тесты работают через детерминированный mock-стенд (`APP_MODE=mock`).

## Быстрый старт (mock-режим, без внешних сервисов)

Требуется Docker + docker compose.

```bash
./scripts/dev_up.sh          # = cp .env.example .env + docker compose up --build -d + ожидание healthcheck
```

Откройте http://localhost:8000 — логин/пароль из `.env` (`admin`/`admin` по умолчанию).

Кабинет, 4 экрана:

| Экран | URL | Что делает |
|---|---|---|
| Настройка агента | `/agent` | имя, компания, приветствие, инструкция, цель, вопросы, обязательные поля, голос, макс. длительность, флаг уведомления о записи |
| Тестовый звонок | `/test-call` | номер, имя, описание заявки, кнопка «Позвонить», живой статус; в mock-режиме вы играете клиента текстом (можно перебивать) |
| История звонков | `/calls` | дата, телефон, статус, длительность, результат |
| Карточка звонка | `/calls/{id}` | транскрипция, резюме, собранные данные, запись, ошибка, метрики |

### Скриптованный «звонок» из CLI

```bash
# in-process (без стенда, чистый Python):
python3 scripts/simulate_call.py --scenario happy

# через поднятый стенд (API + WebSocket-мост):
python3 scripts/simulate_call.py --api-url http://localhost:8000 --scenario happy
```

Сценарии: `happy`, `barge_in`, `no_answer`, `max_duration`, `hangup`.
Скрипт печатает диалог, итоговый результат, метрики латентности и проверку HMAC webhook'а.

### Эталонный приёмник webhook

```bash
WEBHOOK_SECRET=change-me-webhook python3 scripts/webhook_receiver.py --port 9000
# затем передавайте callback_url: http://host.docker.internal:9000/webhook
```

## API

Аутентификация: cookie `session` (после `POST /api/v1/login`) или `Authorization: Bearer <JWT>`
(токен возвращает `POST /api/v1/login`). Текстовый агент заказчика использует Bearer.

```
POST /api/v1/calls
{
  "agent_id": "agent_default",
  "phone": "+79261234567",              // E.164, иначе 422
  "external_lead_id": "lead-42",
  "idempotency_key": "idem-1",           // повтор с тем же ключом НЕ создаёт второй звонок
  "context": {
    "name": "Александр", "source": "avito",
    "service": "продвижение мебельного производства",
    "last_message": "", "conversation_summary": "",
    "known_fields": {"city": "Москва", "business_area": "производство мебели"}
  },
  "callback_url": "https://example.com/webhook"
}
→ 202 {"call_request_id": "...", "status": "queued"}
```

Прочее: `GET /api/v1/calls`, `GET /api/v1/calls/{id}`, `GET /api/v1/calls/by-request/{request_id}`,
`GET|PUT /api/v1/agents/agent_default`, `GET /healthz`, WS `/ws/mock-client/{call_request_id}` (mock).

### Webhook `call.completed`

```
POST {callback_url}
X-Signature-SHA256: sha256=<hex(hmac_sha256(WEBHOOK_SECRET, raw_body))>
{"event": "call.completed", "call_id": "...", "external_lead_id": "...",
 "status": "completed", "summary": "...", "result": {…}}
```

Доставка: 1 попытка + 2 ретрая с бэкоффом (`WEBHOOK_RETRY_DELAYS=2,4` сек).

## Тесты

```bash
pip install -r requirements.txt
pytest                        # tests/core (оркестрация, E2E в mock) + tests/api (FastAPI TestClient)
python3 scripts/run_core_tests.py   # ядро без зависимостей — работает на чистом Python 3.12+
```

### Соответствие DoD (раздел 6 ТЗ) → тесты

| Пункт чеклиста | Тест |
|---|---|
| POST с контекстом → queued | `tests/api/test_calls_api.py::test_create_call_queued` |
| Персонализированное приветствие (имя+контекст) | `tests/core/test_e2e_mock.py::test_full_happy_path_acceptance`, `tests/core/test_prompts.py` |
| Уведомление о записи при включённом флаге | `test_e2e_mock.py::test_full_happy_path_acceptance`, `test_prompts.py` (и тест выключенного флага) |
| Не спрашивает город/тип бизнеса (known_fields) | `test_e2e_mock.py::test_full_happy_path_acceptance` |
| Спрашивает потребность и бюджет | `test_e2e_mock.py::test_full_happy_path_acceptance` |
| Барж-ин: агент замолкает, t_barge_in замерен | `test_e2e_mock.py::test_full_happy_path_acceptance` |
| save_call_result со всеми обязательными полями | `test_e2e_mock.py::test_full_happy_path_acceptance` |
| completed + длительность + причина | `test_e2e_mock.py::test_full_happy_path_acceptance` |
| Webhook доставлен, HMAC валиден, external_lead_id совпадает | `test_e2e_mock.py::test_full_happy_path_acceptance`, `tests/core/test_webhooks.py` |
| Повторный POST не создал второй звонок | `test_e2e_mock.py::test_idempotency`, `tests/api::test_idempotent_repeat_returns_same_request_id` |
| Карточка: транскрипция, резюме, данные | данные в `to_public_dict` проверяет `test_e2e_mock.py`; рендер — `tests/api::test_ui_pages_render` |
| Недозвон → no_answer; макс. длительность → вежливое завершение | `test_e2e_mock.py::test_no_answer_flow`, `::test_max_duration_polite_finish` |
| Невалидный номер → 422 | `tests/api::test_invalid_phone_422`, `tests/core/test_phone_and_masking.py` |
| State machine без недопустимых переходов | `tests/core/test_state_machine.py` |

## Боевой запуск (реальная телефония)

Чеклист:

1. **VPS в Европе** (допущение 2: прямой доступ к OpenAI из РФ недоступен; RTT из Европы приемлем и до OpenAI, и до SIP-плеча в РФ). Установить Docker.
2. **SIP-транк** Novofon/Zadarma-класса: получить SIP URI, логин, пароль, исходящий номер.
3. **Заполнить `.env`**:
   - `APP_MODE=real`
   - `OPENAI_API_KEY=sk-...` (бюджет демо ~$20)
   - `SIP_URI`, `SIP_LOGIN`, `SIP_PASSWORD`, `SIP_FROM_NUMBER`, `SIP_PROVIDER`
   - Сменить `ADMIN_LOGIN`, `ADMIN_PASSWORD`, `JWT_SECRET`, `WEBHOOK_SECRET`
   - При необходимости подкрутить `VAD_THRESHOLD`, `VAD_SILENCE_MS`, `VAD_PREFIX_PADDING_MS` (пороги тишины придётся тюнить в бою)
4. `docker compose up -d --build` → `GET /healthz` зелёный; в `logs/api.log` строка `openai_rtt` (RTT до OpenAI).
5. Тестовый звонок себе с экрана `/test-call`.
6. Передать текстовому агенту заказчика: URL API, JWT-логин, `WEBHOOK_SECRET`, формат webhook (выше). Для проверки подписи — `scripts/webhook_receiver.py`.

⚠️ Интеграция `APP_MODE=real` (SIP-коннектор OpenAI Realtime) требует внешних учётных
данных (`OPENAI_API_KEY`, `SIP_*`) и тестируется на реальном транке после деплоя на VPS;
локально весь конвейер оркестрации и API проверяется через mock-стенд (`APP_MODE=mock`).
Первый боевой запуск начинайте с тестового звонка на свой номер.

### Критерий боевого теста (метрика эффективности, допущение 4)

Серия из **10 тестовых звонков**: **≥ 8** должны завершиться вызовом `save_call_result`
со всеми обязательными полями при латентностях в целевых пределах
(приветствие < 1 с; ответ ≤ 1,2 с, допустимо 2 с; остановка при перебивании ≤ 500–700 мс).
Метрики каждого звонка — в `logs/api.log` (`call_finished`, поля `t_greeting`, `t_response`, `t_barge_in`)
и в карточке звонка.

## Версии v2 (out of scope)

Повторные попытки дозвона, детект автоответчика, перевод на менеджера, массовый обзвон,
CRM-интеграции, дашборды.

## Лицензия

[MIT](LICENSE) © 2026 Gleb Sergeevich Loktionov.
