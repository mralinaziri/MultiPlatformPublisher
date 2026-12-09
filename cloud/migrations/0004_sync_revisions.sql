-- K-074: the engine's periodic sync used to rewrite plans and payments with
-- whatever its local database held, even when the owner had just changed the
-- value in the panel. A `pending` row here means "the panel changed this; do
-- not let the engine write until it reports the same content back".
CREATE TABLE IF NOT EXISTS sync_revisions (
  key TEXT PRIMARY KEY,
  revision INTEGER NOT NULL DEFAULT 0,
  pending INTEGER NOT NULL DEFAULT 0,
  content_hash TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL DEFAULT 0
);

INSERT OR IGNORE INTO sync_revisions (key, revision, pending, content_hash, updated_at)
VALUES ('plans', 0, 0, '', 0), ('payments', 0, 0, '', 0);
