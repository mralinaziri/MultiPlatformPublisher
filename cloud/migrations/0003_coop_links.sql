-- Cooperation links the owner pastes once and the bot hands out one at a time.
-- A link is claimed by exactly one volunteer and never handed to a second
-- person; `deliveries` counts how many times that owner's link was shown.

CREATE TABLE IF NOT EXISTS coop_links (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  url            TEXT NOT NULL,
  label          TEXT NOT NULL DEFAULT '',
  note           TEXT NOT NULL DEFAULT '',
  position       INTEGER NOT NULL DEFAULT 0,
  active         INTEGER NOT NULL DEFAULT 1,
  assigned_user_id TEXT NOT NULL DEFAULT '',
  assigned_name  TEXT NOT NULL DEFAULT '',
  assigned_at    INTEGER NOT NULL DEFAULT 0,
  deliveries     INTEGER NOT NULL DEFAULT 0,
  created_at     INTEGER NOT NULL DEFAULT 0,
  updated_at     INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS ix_coop_links_free ON coop_links (active, assigned_user_id, position);

-- One row per hand-off, so the owner can see when a link was shown again.
CREATE TABLE IF NOT EXISTS coop_deliveries (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  link_id INTEGER NOT NULL,
  user_id TEXT NOT NULL DEFAULT '',
  at      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_coop_deliveries_link ON coop_deliveries (link_id, at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_coop_links_user
  ON coop_links (assigned_user_id) WHERE assigned_user_id <> '';
