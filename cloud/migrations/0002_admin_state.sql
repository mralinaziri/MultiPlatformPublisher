-- A pending admin prompt (card number, plan price) lives in D1 so a half typed
-- edit survives a Worker restart; it expires on its own after 15 minutes.
CREATE TABLE IF NOT EXISTS admin_state (
  telegram_user_id TEXT PRIMARY KEY,
  bot_key          TEXT NOT NULL DEFAULT '',
  step             TEXT NOT NULL DEFAULT '',
  payload          TEXT NOT NULL DEFAULT '{}',
  updated_at       INTEGER NOT NULL DEFAULT 0
);
