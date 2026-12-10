"""Migration 32: additive, idempotent, and it keeps every earlier row."""

from __future__ import annotations

import sqlite3

from sqlalchemy import create_engine, text

from mpp.database.migrations import SCHEMA_VERSION, initialize, _membership_engine

# The shape a phase-1 database had: migration 31 applied, no phase-2 columns.
OLD_SCHEMA = """
CREATE TABLE schema_migrations (
    version INTEGER PRIMARY KEY, name VARCHAR(128) NOT NULL, applied_at DATETIME NOT NULL
);
INSERT INTO schema_migrations (version, name, applied_at) VALUES (31, 'x', CURRENT_TIMESTAMP);
CREATE TABLE accounts (id INTEGER PRIMARY KEY, platform VARCHAR(32), kind VARCHAR(16),
    label VARCHAR(128), enabled BOOLEAN, status VARCHAR(24));
INSERT INTO accounts (id, platform, kind, label, enabled, status)
    VALUES (1, 'telegram', 'bot', 'main', 1, 'active');
CREATE TABLE bots (id INTEGER PRIMARY KEY, account_id INTEGER, username VARCHAR(256),
    token_ciphertext BLOB, created_at DATETIME, bot_user_id VARCHAR(32), token_sha256 VARCHAR(64));
CREATE TABLE coop_groups (
    id INTEGER PRIMARY KEY, platform VARCHAR(32) NOT NULL, external_id VARCHAR(256) NOT NULL,
    title VARCHAR(512) NOT NULL, invite_link TEXT NOT NULL, enabled BOOLEAN NOT NULL,
    status VARCHAR(24) NOT NULL, source VARCHAR(24) NOT NULL, assigned_helper_id INTEGER,
    assigned_at DATETIME, completed_at DATETIME, last_error TEXT, deleted_at DATETIME,
    created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL);
CREATE TABLE coop_bots (
    id INTEGER PRIMARY KEY, account_id INTEGER, bot_user_id VARCHAR(32) NOT NULL,
    username VARCHAR(256) NOT NULL, title VARCHAR(256) NOT NULL, active BOOLEAN NOT NULL,
    can_join_groups BOOLEAN, last_checked_at DATETIME, last_error VARCHAR(300),
    created_at DATETIME NOT NULL);
CREATE TABLE coop_helpers (id INTEGER PRIMARY KEY, telegram_user_id VARCHAR(64) NOT NULL,
    username VARCHAR(128) NOT NULL, full_name VARCHAR(256) NOT NULL, status VARCHAR(24) NOT NULL,
    completed_tasks INTEGER NOT NULL, rejected_tasks INTEGER NOT NULL, last_request_at DATETIME,
    last_active_at DATETIME NOT NULL, created_at DATETIME NOT NULL);
CREATE TABLE coop_tasks (
    id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL, helper_id INTEGER NOT NULL,
    bot_ids_json TEXT NOT NULL, status VARCHAR(24) NOT NULL, attempts INTEGER NOT NULL,
    assigned_at DATETIME NOT NULL, deadline_at DATETIME, finished_at DATETIME, last_error TEXT,
    result_json TEXT NOT NULL, created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL);
CREATE TABLE coop_group_bots (
    id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL, bot_id INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL, checked_at DATETIME, verified_at DATETIME,
    checked_by VARCHAR(64) NOT NULL, note VARCHAR(300) NOT NULL);

INSERT INTO coop_bots (id, account_id, bot_user_id, username, title, active, created_at)
    VALUES (1, 1, '900001', 'mainbot', 'Main', 1, CURRENT_TIMESTAMP);
INSERT INTO coop_groups (id, platform, external_id, title, invite_link, enabled, status,
        source, created_at, updated_at)
    VALUES (1, 'telegram', '@kept_group', 'Kept', '', 1, 'waiting', 'panel',
            CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);
INSERT INTO coop_groups (id, platform, external_id, title, invite_link, enabled, status,
        source, created_at, updated_at)
    VALUES (2, 'telegram', '-1001234567890', 'With link', 'https://t.me/+abcdef', 1,
            'waiting', 'helper_pool', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);
INSERT INTO coop_group_bots (group_id, bot_id, status, checked_at, verified_at, checked_by, note)
    VALUES (2, 1, 'verified', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 'helper', 'ok');
INSERT INTO coop_tasks (id, group_id, helper_id, bot_ids_json, status, attempts, assigned_at,
        result_json, created_at, updated_at)
    VALUES (1, 2, 1, '[1]', 'completed', 2, CURRENT_TIMESTAMP, '{}',
            CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);
"""


def _build(tmp_path):
    path = tmp_path / "phase1.db"
    conn = sqlite3.connect(path)
    conn.executescript(OLD_SCHEMA)
    conn.commit()
    conn.close()
    return path, create_engine(f"sqlite:///{path.as_posix()}")


def _columns(engine, table: str) -> set[str]:
    with engine.begin() as conn:
        rows = conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
    return {row[1] for row in rows}


def _tables(engine) -> set[str]:
    with engine.begin() as conn:
        rows = conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'")
        ).fetchall()
    return {row[0] for row in rows}


def test_migration_adds_the_matrix_and_keeps_old_rows(tmp_path):
    path, engine = _build(tmp_path)
    with engine.begin() as conn:
        _membership_engine(conn)

    tables = _tables(engine)
    assert {"bot_group_memberships", "membership_checks", "membership_events"} <= tables
    assert {"id_kind", "priority", "difficulty", "next_check_at"} <= _columns(
        engine, "coop_groups"
    )
    assert {"expires_at", "released_at", "release_reason", "score"} <= _columns(
        engine, "coop_tasks"
    )
    assert {"token_state", "last_error_code"} <= _columns(engine, "coop_bots")

    with engine.begin() as conn:
        groups = conn.execute(
            text("SELECT id, external_id, id_kind FROM coop_groups ORDER BY id")
        ).fetchall()
        cells = conn.execute(
            text("SELECT group_id, bot_id, status, last_verified_at "
                 "FROM bot_group_memberships")
        ).fetchall()
        tasks = conn.execute(text("SELECT id, attempts, status FROM coop_tasks")).fetchall()

    # Nothing was dropped: the earlier rows are all still there.
    assert [tuple(row) for row in groups] == [
        (1, "@kept_group", "username"),
        (2, "-1001234567890", "chat_id"),
    ]
    assert [tuple(row) for row in tasks] == [(1, 2, "completed")]
    # The old verdict was copied into the canonical table.
    assert [(row[0], row[1], row[2]) for row in cells] == [(2, 1, "verified")]
    assert cells[0][3] is not None


def test_migration_is_idempotent(tmp_path):
    _path, engine = _build(tmp_path)
    with engine.begin() as conn:
        _membership_engine(conn)
    with engine.begin() as conn:
        _membership_engine(conn)          # a second run must not raise or duplicate
    with engine.begin() as conn:
        cells = conn.execute(
            text("SELECT COUNT(*) FROM bot_group_memberships")
        ).scalar()
        groups = conn.execute(text("SELECT COUNT(*) FROM coop_groups")).scalar()
    assert cells == 1
    assert groups == 2


def test_full_initialize_reaches_the_current_version(tmp_path):
    path = tmp_path / "fresh.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    initialize(engine)
    initialize(engine)                    # a second start is a no-op
    with engine.begin() as conn:
        version = conn.execute(text("SELECT MAX(version) FROM schema_migrations")).scalar()
        tables = {
            row[0] for row in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            ).fetchall()
        }
    assert int(version) == SCHEMA_VERSION == 33
    assert "bot_group_memberships" in tables
    assert "coop_group_bots" in tables    # legacy table is kept on purpose
    # v33: the volunteer report queue and the queued notices.
    assert "coop_reports" in tables
    assert "coop_notifications" in tables
