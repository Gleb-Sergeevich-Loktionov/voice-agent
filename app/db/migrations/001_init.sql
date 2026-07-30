-- Схема MVP: агенты, заявки на звонок (очередь + идемпотентность), звонки.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    config JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS call_requests (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents(id),
    phone TEXT NOT NULL,
    external_lead_id TEXT NOT NULL DEFAULT '',
    idempotency_key TEXT NOT NULL UNIQUE,  -- идемпотентность на уровне БД
    context JSONB NOT NULL DEFAULT '{}',
    callback_url TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS calls (
    id TEXT PRIMARY KEY,
    call_request_id TEXT NOT NULL UNIQUE REFERENCES call_requests(id),
    agent_id TEXT NOT NULL,
    phone TEXT NOT NULL,
    external_lead_id TEXT NOT NULL DEFAULT '',
    callback_url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'created',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    answered_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ,
    duration_sec INTEGER,
    end_reason TEXT NOT NULL DEFAULT '',
    error TEXT,
    transcript JSONB NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    result JSONB,
    outcome TEXT NOT NULL DEFAULT '',
    metrics JSONB NOT NULL DEFAULT '{}',
    recording_url TEXT,
    webhook_delivered BOOLEAN NOT NULL DEFAULT FALSE,
    webhook_attempts INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS calls_created_at_idx ON calls (created_at DESC);
CREATE INDEX IF NOT EXISTS calls_status_idx ON calls (status);
