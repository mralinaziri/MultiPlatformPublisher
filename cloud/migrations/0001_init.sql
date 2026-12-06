-- MPP Hybrid cloud schema (additive only).
-- Nothing here is a copy of the Windows database: sessions, api_hash, media and
-- destination chat ids never reach D1. Tokens are stored AES-GCM encrypted.

CREATE TABLE IF NOT EXISTS bots (
  bot_key        TEXT PRIMARY KEY,
  account_id     INTEGER NOT NULL UNIQUE,
  username       TEXT NOT NULL DEFAULT '',
  token_enc      TEXT NOT NULL DEFAULT '',
  secret_token   TEXT NOT NULL DEFAULT '',
  config_json    TEXT NOT NULL DEFAULT '{}',
  enabled        INTEGER NOT NULL DEFAULT 1,
  last_update_id INTEGER NOT NULL DEFAULT 0,
  last_update_at INTEGER NOT NULL DEFAULT 0,
  last_error     TEXT,
  created_at     INTEGER NOT NULL DEFAULT 0,
  updated_at     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS plans (
  code          TEXT PRIMARY KEY,
  name          TEXT NOT NULL DEFAULT '',
  price_toman   INTEGER NOT NULL DEFAULT 0,
  group_limit   INTEGER NOT NULL DEFAULT 0,
  duration_days INTEGER NOT NULL DEFAULT 0,
  active        INTEGER NOT NULL DEFAULT 1,
  sort          INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS payments (
  id           INTEGER PRIMARY KEY CHECK (id = 1),
  card_number  TEXT NOT NULL DEFAULT '',
  card_owner   TEXT NOT NULL DEFAULT '',
  instructions TEXT NOT NULL DEFAULT '',
  support_url  TEXT NOT NULL DEFAULT '',
  configured   INTEGER NOT NULL DEFAULT 0,
  updated_at   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS customers (
  telegram_user_id TEXT PRIMARY KEY,
  code             TEXT NOT NULL DEFAULT '',
  display_name     TEXT NOT NULL DEFAULT '',
  status           TEXT NOT NULL DEFAULT '',
  balance          INTEGER NOT NULL DEFAULT 0,
  plan_code        TEXT NOT NULL DEFAULT '',
  group_limit      INTEGER NOT NULL DEFAULT 0,
  daily_limit      INTEGER NOT NULL DEFAULT 0,
  daily_used       INTEGER NOT NULL DEFAULT 0,
  updated_at       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS armed_plans (
  bot_key   TEXT NOT NULL,
  user_id   TEXT NOT NULL,
  plan_code TEXT NOT NULL,
  amount    INTEGER NOT NULL DEFAULT 0,
  armed_at  INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (bot_key, user_id)
);

CREATE TABLE IF NOT EXISTS jobs (
  job_id      TEXT PRIMARY KEY,
  kind        TEXT NOT NULL,
  bot_key     TEXT NOT NULL DEFAULT '',
  account_id  INTEGER,
  payload     TEXT NOT NULL DEFAULT '{}',
  state       TEXT NOT NULL DEFAULT 'queued',
  lease_owner TEXT NOT NULL DEFAULT '',
  attempts    INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 5,
  not_before  INTEGER NOT NULL DEFAULT 0,
  lease_until INTEGER NOT NULL DEFAULT 0,
  result_json TEXT,
  error       TEXT,
  created_at  INTEGER NOT NULL DEFAULT 0,
  updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_jobs_claim ON jobs (state, not_before, created_at);
CREATE INDEX IF NOT EXISTS ix_jobs_state ON jobs (state);

CREATE TABLE IF NOT EXISTS engines (
  engine_id    TEXT PRIMARY KEY,
  version      TEXT NOT NULL DEFAULT '',
  status       TEXT NOT NULL DEFAULT 'offline',
  last_seen    INTEGER NOT NULL DEFAULT 0,
  running_jobs INTEGER NOT NULL DEFAULT 0,
  pending_jobs INTEGER NOT NULL DEFAULT 0,
  internet     TEXT NOT NULL DEFAULT '',
  telegram     TEXT NOT NULL DEFAULT '',
  cpu_percent  REAL NOT NULL DEFAULT 0,
  memory_percent REAL NOT NULL DEFAULT 0,
  uptime_seconds INTEGER NOT NULL DEFAULT 0,
  updated_at   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS engine_events (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  engine_id TEXT NOT NULL DEFAULT '',
  at        INTEGER NOT NULL DEFAULT 0,
  kind      TEXT NOT NULL DEFAULT '',
  detail    TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS incidents (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  at     INTEGER NOT NULL DEFAULT 0,
  kind   TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS bot_events (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  bot_key TEXT NOT NULL DEFAULT '',
  at      INTEGER NOT NULL DEFAULT 0,
  kind    TEXT NOT NULL DEFAULT '',
  detail  TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_bot_events_bot ON bot_events (bot_key, at);
