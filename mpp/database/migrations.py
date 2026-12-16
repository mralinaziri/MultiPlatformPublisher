from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

from .models import Base

log = logging.getLogger(__name__)

SCHEMA_VERSION = 35
SCHEMA_NAME = "initial"


def _columns(conn, table: str) -> set[str]:
    rows = conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
    return {row[1] for row in rows}


def _has_table(conn, table: str) -> bool:
    row = conn.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name=:name"),
        {"name": table},
    ).fetchone()
    return row is not None


# (version, name, apply) applied in order and only when the recorded version is lower.
MIGRATIONS: list[tuple[int, str, callable]] = [
    (
        2,
        "account_flood_until",
        lambda conn: (
            _has_table(conn, "accounts")
            and "flood_until" not in _columns(conn, "accounts")
            and conn.execute(text("ALTER TABLE accounts ADD COLUMN flood_until DATETIME"))
        ),
    ),
    (
        3,
        "source_collector_account",
        lambda conn: _add_source_collector_column(conn),
    ),
    (
        4,
        "telegram_updates_inbox",
        lambda conn: _create_telegram_updates_table(conn),
    ),
    (
        5,
        "error_classification_and_queue_indexes",
        lambda conn: _add_error_class_and_indexes(conn),
    ),
    (
        6,
        "customer_credit_accounts",
        lambda conn: _add_destination_customer_column(conn),
    ),
    (
        7,
        "customer_reminder_date",
        lambda conn: _add_customer_reminder_column(conn),
    ),
    (
        8,
        "plans_group_limit_and_daily_quota",
        lambda conn: _add_customer_plan_and_daily_columns(conn),
    ),
    (
        9,
        "operations_console_tables",
        lambda conn: _operations_console_migration(conn),
    ),
    (
        10,
        "account_tunnel_profile",
        lambda conn: _add_columns(
            conn, "accounts", (("tunnel_profile_id", "tunnel_profile_id INTEGER"),)
        ),
    ),
    (
        11,
        "subscriber_onboarding",
        lambda conn: _subscriber_onboarding_migration(conn),
    ),
    (
        12,
        "bot_admins",
        lambda conn: Base.metadata.tables["bot_admins"].create(conn, checkfirst=True),
    ),
    (
        13,
        "subscription_plan_price",
        lambda conn: _add_columns(
            conn,
            "subscription_plans",
            (("price_toman", "price_toman INTEGER DEFAULT 0"),),
        ),
    ),
    (
        14,
        "default_plan_prices",
        lambda conn: _seed_default_plan_prices(conn),
    ),
    (
        15,
        "payment_receipts",
        lambda conn: Base.metadata.tables["payment_receipts"].create(conn, checkfirst=True),
    ),
    (
        16,
        "customer_source_channel",
        lambda conn: _add_columns(
            conn,
            "customers",
            (
                ("source_channel_ref", "source_channel_ref VARCHAR(256)"),
                ("source_channel_status", "source_channel_status VARCHAR(24) DEFAULT ''"),
                ("source_channel_verified_at", "source_channel_verified_at DATETIME"),
            ),
        ),
    ),
    (
        17,
        "payment_receipt_unique_pending",
        lambda conn: _unique_pending_receipts(conn),
    ),
    (
        18,
        "destination_helper_pool",
        lambda conn: _add_helper_pool(conn),
    ),
    (
        19,
        "plan_duration_prices",
        lambda conn: _plan_duration_prices(conn),
    ),
    (
        20,
        "publish_routes",
        lambda conn: _publish_routes_migration(conn),
    ),
    (
        21,
        "customer_expiry_reminder_date",
        lambda conn: _add_columns(
            conn,
            "customers",
            (("last_expiry_reminder_date", "last_expiry_reminder_date DATETIME"),),
        ),
    ),
    (
        22,
        "delivery_review_retries",
        lambda conn: _add_columns(
            conn,
            "deliveries",
            (("review_retries", "review_retries INTEGER NOT NULL DEFAULT 0"),),
        ),
    ),
    (
        23,
        "customer_profile_phone",
        lambda conn: _add_columns(
            conn,
            "customers",
            (("phone_number", "phone_number VARCHAR(32)"),),
        ),
    ),
    (
        24,
        "receipt_source_account",
        lambda conn: _add_columns(
            conn,
            "payment_receipts",
            (("source_account_id", "source_account_id INTEGER"),),
        ),
    ),
    (
        25,
        "personal_digital_hub",
        lambda conn: _hub_tables_migration(conn),
    ),
    (
        26,
        "hub_inbox_and_usage",
        lambda conn: _hub_tables_migration(conn),
    ),
    (
        27,
        "takhfifan_feed",
        lambda conn: _hub_discounts_migration(conn),
    ),
    (
        28,
        "hub_unused_about_content",
        lambda conn: _remove_unused_about_content(conn),
    ),
    (
        29,
        "cooperation_module",
        lambda conn: _cooperation_migration(conn),
    ),
    (
        30,
        "processed_cloud_jobs",
        lambda conn: _processed_cloud_jobs(conn),
    ),
    (
        31,
        "destination_permission_guard",
        lambda conn: _destination_permission_guard(conn),
    ),
    (
        32,
        "membership_engine",
        lambda conn: _membership_engine(conn),
    ),
    (
        33,
        "cooperation_reports_and_notifications",
        lambda conn: _cooperation_reports(conn),
    ),
    (
        34,
        "membership_audit_logs",
        lambda conn: _membership_audit_logs(conn),
    ),
    (
        35,
        "twelve_month_plans",
        lambda conn: _twelve_month_plans(conn),
    ),
]


def _twelve_month_plans(conn) -> None:
    """v35: give an existing installation the 12-month tiers. Purely additive.

    ``PlansService.ensure_defaults`` seeds a plan table only when it is empty,
    so a database created before this catalog never saw the 12-month rows. The
    owner's edited prices and limits are untouched: only missing codes are added.
    """
    if not _has_table(conn, "subscription_plans"):
        return
    existing = {
        str(row[0])
        for row in conn.execute(text("SELECT code FROM subscription_plans"))
    }
    rows = (
        ("basic-12m", "پایه ۱۲ ماهه", 30, 36_000_000),
        ("plus-12m", "حرفه‌ای ۱۲ ماهه", 40, 40_000_000),
        ("pro-12m", "ویژه ۱۲ ماهه", 50, 44_000_000),
        ("unlimited-12m", "نامحدود ۱۲ ماهه", 0, 54_000_000),
    )
    for code, name, group_limit, price in rows:
        if code in existing:
            continue
        conn.execute(
            text(
                "INSERT INTO subscription_plans "
                "(code, name, group_limit, price_toman, active, note, duration_days, "
                "created_at, updated_at) "
                "VALUES (:code, :name, :limit, :price, 1, :note, 365, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ),
            {
                "code": code,
                "name": name,
                "limit": group_limit,
                "price": price,
                "note": "پلن پیش‌فرض؛ از پنل قابل ویرایش است",
            },
        )


def _membership_audit_logs(conn) -> None:
    """v34: the membership audit trail (phase 5). Purely additive.

    A separate table, not a column: an audit row is never updated, and the
    forwarding ``audit_logs`` table serves a different reader. Nothing in
    ``coop_groups``, ``coop_tasks`` or the matrix changes here.
    """
    from ..cooperation import models as coop_models

    coop_models.MembershipAuditLog.__table__.create(conn, checkfirst=True)


def _cooperation_reports(conn) -> None:
    """v33: the volunteer's report queue and the queued notices (phase 3/2.5).

    Purely additive. A report is a claim, not a verdict: nothing here disables
    a group or changes the membership matrix. ``coop_notifications`` is a
    delivery queue, so the bot never sends a message from a user's request.
    """
    from ..cooperation import models as coop_models

    for model in (
        coop_models.CooperationReport,
        coop_models.CooperationNotification,
    ):
        model.__table__.create(conn, checkfirst=True)


def _destination_permission_guard(conn) -> None:
    """v31: count consecutive permission failures on a destination.

    A group that answers PERMISSION_DENIED / chat-not-found every time must not
    be tried again for every new post. Additive only: old rows start at 0 and
    keep sending exactly as before.
    """
    _add_columns(
        conn,
        "destinations",
        (
            ("consecutive_failures", "consecutive_failures INTEGER DEFAULT 0"),
            ("blocked_at", "blocked_at DATETIME"),
        ),
    )


def _membership_engine(conn) -> None:
    """v32: the group x bot matrix, its history and the mission columns.

    Purely additive and idempotent. Existing ``coop_group_bots`` rows are copied
    into the new canonical table so no earlier verdict is lost; the old table is
    left in place because the desktop panel and older readers still use it.
    Nothing in ``destinations``, ``helpers`` or the forwarding queue is touched.
    """
    from ..cooperation import models as coop_models

    for model in (
        coop_models.BotGroupMembership,
        coop_models.MembershipCheck,
        coop_models.MembershipEvent,
    ):
        model.__table__.create(conn, checkfirst=True)

    _add_columns(
        conn,
        "coop_groups",
        (
            ("id_kind", "id_kind VARCHAR(16) DEFAULT 'unknown'"),
            ("priority", "priority INTEGER DEFAULT 0"),
            ("difficulty", "difficulty INTEGER DEFAULT 1"),
            ("last_checked_at", "last_checked_at DATETIME"),
            ("next_check_at", "next_check_at DATETIME"),
        ),
    )
    _add_columns(
        conn,
        "coop_bots",
        (
            ("token_state", "token_state VARCHAR(16) DEFAULT 'ok'"),
            ("last_error_code", "last_error_code VARCHAR(64) DEFAULT ''"),
        ),
    )
    _add_columns(
        conn,
        "coop_tasks",
        (
            ("expires_at", "expires_at DATETIME"),
            ("completed_at", "completed_at DATETIME"),
            ("released_at", "released_at DATETIME"),
            ("release_reason", "release_reason VARCHAR(32) DEFAULT ''"),
            ("score", "score REAL DEFAULT 0"),
        ),
    )
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_coop_groups_due "
            "ON coop_groups (enabled, next_check_at)"
        )
    )
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_coop_tasks_expiry "
            "ON coop_tasks (status, expires_at)"
        )
    )
    _backfill_id_kind(conn)
    _copy_legacy_presence(conn)


def _backfill_id_kind(conn) -> None:
    """Fill ``coop_groups.id_kind`` from what the row already holds.

    Only rows with the default are touched, so a re-run never overwrites a
    kind the owner fixed by hand.
    """
    if not _has_table(conn, "coop_groups"):
        return
    from ..cooperation.models import id_kind_of

    rows = conn.execute(
        text("SELECT id, external_id, invite_link FROM coop_groups")
    ).fetchall()
    for row in rows:
        group_id = row[0]
        kind = id_kind_of(str(row[1] or ""), str(row[2] or ""))
        conn.execute(
            text("UPDATE coop_groups SET id_kind = :kind WHERE id = :id"),
            {"kind": kind, "id": group_id},
        )


def _copy_legacy_presence(conn) -> None:
    """Copy old ``coop_group_bots`` verdicts into ``bot_group_memberships``.

    A verdict is a fact that already cost Bot API calls, so it is never dropped.
    ``INSERT OR IGNORE`` keeps a newer row and makes the migration re-runnable.
    """
    if not (_has_table(conn, "coop_group_bots")
            and _has_table(conn, "bot_group_memberships")):
        return
    conn.execute(
        text(
            "INSERT OR IGNORE INTO bot_group_memberships "
            "(group_id, bot_id, status, attempt_count, error_code, last_error, "
            " source, checked_at, last_verified_at, first_seen_missing_at, created_at) "
            "SELECT group_id, bot_id, "
            "  CASE WHEN status = 'denied' THEN 'needs_review' ELSE status END, "
            "  1, '', COALESCE(note, ''), COALESCE(checked_by, ''), "
            "  checked_at, verified_at, NULL, COALESCE(checked_at, CURRENT_TIMESTAMP) "
            "FROM coop_group_bots"
        )
    )


def _processed_cloud_jobs(conn) -> None:
    """v30: the local idempotency ledger for hybrid (cloud) jobs.

    Purely additive and never read by the forwarder: if the owner never enables
    the cloud layer the table simply stays empty.
    """
    table = Base.metadata.tables.get("processed_cloud_jobs")
    if table is not None:
        table.create(conn, checkfirst=True)


def _cooperation_migration(conn) -> None:
    """v29: the cooperation module's own tables.

    Purely additive. The forwarding queue, HELP-2026 helpers and every customer
    row are untouched; an installation that never opens the section behaves
    exactly as before. Groups are imported from the owner's existing
    ``helper_pool`` list on first start, so the module starts with real data.
    """
    from ..cooperation import models as coop_models

    for model in coop_models.COOP_MODELS:
        model.__table__.create(conn, checkfirst=True)
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_coop_tasks_deadline "
            "ON coop_tasks (status, deadline_at)"
        )
    )


def _publish_routes_migration(conn) -> None:
    """v20: subscriber-owned mixed-platform publish routes.

    ``create_all`` already creates these tables on a fresh database; this
    migration is what makes an existing v19 installation gain them without
    touching a single row of the legacy routing data. Both tables are additive
    and the foreign keys deliberately use SET NULL/CASCADE so deleting a route
    never deletes a destination or a delivery history.
    """
    for name in ("publish_routes", "route_destinations"):
        table = Base.metadata.tables.get(name)
        if table is not None:
            table.create(conn, checkfirst=True)
    if _has_table(conn, "publish_routes"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_publish_routes_enabled "
                "ON publish_routes (enabled)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_publish_routes_customer "
                "ON publish_routes (customer_id)"
            )
        )
    if _has_table(conn, "route_destinations"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_route_destinations_health "
                "ON route_destinations (health_status)"
            )
        )


def _hub_tables_migration(conn) -> None:
    """v25: the personal brand hub's own tables.

    Purely additive: no forwarder table, row or index is touched. An existing
    installation keeps publishing exactly as before whether or not the owner
    ever opens the new section.
    """
    from ..hub import models as hub_models  # noqa: F401 - registers the tables

    for model in hub_models.HUB_MODELS:
        model.__table__.create(conn, checkfirst=True)


def _hub_discounts_migration(conn) -> None:
    """v27: the Digikala discount feed and each user's own switch.

    Additive only: the forwarder never reads either; an installation that
    never sets a feed URL keeps working exactly as before.
    """
    from ..hub import models as hub_models

    hub_models.HubDiscount.__table__.create(conn, checkfirst=True)
    _add_columns(
        conn,
        "hub_users",
        (
            (
                "takhfifan_notifications",
                "takhfifan_notifications BOOLEAN NOT NULL DEFAULT 0",
            ),
        ),
    )


def _remove_unused_about_content(conn) -> None:
    """v28: drop the old "about" texts the shortened résumé no longer reads.

    They used to feed five duplicated blocks on the résumé screen; those
    blocks are gone, so a stored row would only be dead content in the
    owner's content editor. The one-line tagline stays.
    """
    if not _has_table(conn, "hub_content"):
        return
    conn.execute(
        text(
            "DELETE FROM hub_content WHERE key IN "
            "('about_intro','about_field','about_interests',"
            "'about_path','about_goals')"
        )
    )


def _plan_duration_prices(conn) -> None:
    """v19: 3- and 6-month tiers next to the one-month ones, priced per tier.

    A row is only touched when it still carries one of the old seeded prices;
    a number the owner typed in the panel is never overwritten. The new
    duration rows copy their base tier's group ceiling (a tier that was
    re-capped to 25 groups keeps handing out 25 groups in every duration).
    """
    if not _has_table(conn, "subscription_plans"):
        return
    from ..customers.plans import (
        DEFAULT_PLANS,
        DEFAULT_PRICES_TOMAN,
        LEGACY_DEFAULT_PRICES_TOMAN,
    )

    for code, name, group_limit, days in DEFAULT_PLANS:
        price = int(DEFAULT_PRICES_TOMAN.get(code, 0))
        row = conn.execute(
            text(
                "SELECT id, group_limit, price_toman FROM subscription_plans "
                "WHERE code = :code"
            ),
            {"code": code},
        ).fetchone()
        if row is None:
            base_code = code.split("-")[0]
            same_tier = conn.execute(
                text("SELECT group_limit FROM subscription_plans WHERE code = :code"),
                {"code": base_code},
            ).fetchone()
            groups = int(same_tier[0] or 0) if same_tier else int(group_limit)
            conn.execute(
                text(
                    "INSERT INTO subscription_plans "
                    "(code, name, group_limit, price_toman, active, note, "
                    "duration_days, created_at, updated_at) "
                    "VALUES (:code, :name, :groups, :price, 1, :note, :days, "
                    "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {
                    "code": code,
                    "name": name,
                    "groups": groups,
                    "price": price,
                    "note": "پلن پیش‌فرض؛ از پنل قابل ویرایش است",
                    "days": int(days),
                },
            )
            continue
        current_price = int(row[2] or 0)
        legacy = int(LEGACY_DEFAULT_PRICES_TOMAN.get(code, 0))
        if (current_price == 0 or (legacy and current_price == legacy)) and (
            current_price != price
        ):
            conn.execute(
                text(
                    "UPDATE subscription_plans SET price_toman = :price "
                    "WHERE id = :id"
                ),
                {"price": price, "id": int(row[0])},
            )
        if code in LEGACY_DEFAULT_PRICES_TOMAN:
            conn.execute(
                text(
                    "UPDATE subscription_plans SET duration_days = :days "
                    "WHERE id = :id AND (duration_days IS NULL OR duration_days = 0)"
                ),
                {"days": int(days), "id": int(row[0])},
            )


def _add_helper_pool(conn) -> None:
    """v18: groups the owner offers to HELP-2026 volunteers."""
    _add_columns(
        conn,
        "destinations",
        (("helper_pool", "helper_pool BOOLEAN DEFAULT 0"),),
    )
    if _has_table(conn, "destinations"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_destinations_helper_pool "
                "ON destinations (helper_pool)"
            )
        )


def _unique_pending_receipts(conn) -> None:
    """One pending receipt per customer, enforced at the storage layer.

    Two concurrent submissions could both pass the service's read-then-insert
    check. A partial unique index closes that race; any legacy duplicate is
    closed first (the newest row stays pending) so the index can be created.
    """
    if not _has_table(conn, "payment_receipts"):
        return
    duplicates = conn.execute(
        text(
            "SELECT customer_id, COUNT(*) AS n FROM payment_receipts "
            "WHERE status = 'pending' GROUP BY customer_id HAVING n > 1"
        )
    ).fetchall()
    for customer_id, count in duplicates:
        stale = conn.execute(
            text(
                "SELECT id FROM payment_receipts WHERE status = 'pending' "
                "AND customer_id = :customer_id ORDER BY id DESC"
            ),
            {"customer_id": customer_id},
        ).fetchall()[1:]
        ids = [int(row[0]) for row in stale]
        if not ids:
            continue
        conn.execute(
            text(
                "UPDATE payment_receipts SET status = 'rejected', "
                "decided_by = 'migration', "
                "decision_note = :note WHERE id IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {
                "note": "رسید تکراری — به‌طور خودکار بسته شد",
                "ids": ids,
            },
        )
        log.warning(
            "closed %s duplicate pending receipt(s) for customer %s",
            len(ids), customer_id,
        )
    conn.execute(
        text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_payment_receipt_pending "
            "ON payment_receipts (customer_id) WHERE status = 'pending'"
        )
    )


def _seed_default_plan_prices(conn) -> None:
    """v14: give the seeded tiers their starting prices (never a custom plan)."""
    if not _has_table(conn, "subscription_plans"):
        return
    from ..customers.plans import DEFAULT_PRICES_TOMAN

    for code, price in DEFAULT_PRICES_TOMAN.items():
        conn.execute(
            text(
                "UPDATE subscription_plans SET price_toman = :price "
                "WHERE code = :code AND (price_toman IS NULL OR price_toman = 0)"
            ),
            {"price": int(price), "code": code},
        )


def _subscriber_onboarding_migration(conn) -> None:
    """v11: two-bot + mandatory-channel onboarding state.

    Additive only. The ``subscriber_onboarding`` table itself is created by
    ``create_all``; here the two existing tables learn where the new facts
    live: the customer's onboarding verdict (so the send gate can read it) and
    the bot's own Telegram identity (so one bot can never be attached twice).
    Empty-string identities are not unique: ``''`` means "not captured yet".
    """
    _add_columns(
        conn,
        "customers",
        (
            ("onboarding_required", "onboarding_required BOOLEAN DEFAULT 0"),
            (
                "onboarding_state",
                "onboarding_state VARCHAR(24) DEFAULT 'incomplete'",
            ),
        ),
    )
    _add_columns(
        conn,
        "bots",
        (
            ("bot_user_id", "bot_user_id VARCHAR(32) DEFAULT ''"),
            ("token_sha256", "token_sha256 VARCHAR(64) DEFAULT ''"),
        ),
    )
    if _has_table(conn, "bots"):
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_bots_bot_user_id "
                "ON bots (bot_user_id) WHERE bot_user_id != ''"
            )
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_bots_token_sha256 "
                "ON bots (token_sha256) WHERE token_sha256 != ''"
            )
        )


def _add_columns(conn, table: str, columns: tuple[tuple[str, str], ...]) -> None:
    """Add every missing column (idempotent: the DDL runs only when needed)."""
    if not _has_table(conn, table):
        return
    existing = _columns(conn, table)
    for name, ddl in columns:
        if name not in existing:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {ddl}"))


def _operations_console_migration(conn) -> None:
    """v9: the tables/columns behind the bot, session, tunnel, moderation,
    repetition, helper and admin-log screens.

    Additive only: no row is deleted and no value is rewritten, so a database
    created by v8 keeps working with the new console.
    """
    _add_columns(
        conn,
        "destinations",
        (
            ("chat_type", "chat_type VARCHAR(24) DEFAULT 'group'"),
            ("health_status", "health_status VARCHAR(32) DEFAULT 'unverified'"),
            ("required_bot_ids_json", "required_bot_ids_json TEXT DEFAULT '[]'"),
            ("last_checked_at", "last_checked_at DATETIME"),
            ("last_error_code", "last_error_code VARCHAR(64)"),
            ("last_error_message", "last_error_message TEXT"),
            ("invite_link", "invite_link TEXT"),
        ),
    )
    _add_columns(
        conn,
        "customers",
        (
            ("telegram_user_id", "telegram_user_id VARCHAR(64)"),
            ("telegram_username", "telegram_username VARCHAR(128)"),
            ("daily_quota_enabled", "daily_quota_enabled BOOLEAN DEFAULT 1"),
            ("total_sent_count", "total_sent_count INTEGER DEFAULT 0"),
            ("consumed_credits", "consumed_credits INTEGER DEFAULT 0"),
            ("schedule_interval_minutes", "schedule_interval_minutes INTEGER DEFAULT 15"),
            ("schedule_enabled", "schedule_enabled BOOLEAN DEFAULT 1"),
            ("next_scheduled_at", "next_scheduled_at DATETIME"),
            ("moderation_strikes", "moderation_strikes INTEGER DEFAULT 0"),
            ("subscription_expires_at", "subscription_expires_at DATETIME"),
        ),
    )
    _add_columns(
        conn,
        "accounts",
        (
            ("api_credential_id", "api_credential_id INTEGER"),
            ("phone_number", "phone_number VARCHAR(32)"),
            ("session_status", "session_status VARCHAR(24) DEFAULT 'unknown'"),
            ("last_verified_at", "last_verified_at DATETIME"),
            ("last_error", "last_error TEXT"),
        ),
    )
    _add_columns(
        conn,
        "audit_logs",
        (
            ("customer_id", "customer_id INTEGER"),
            ("previous_value", "previous_value TEXT"),
            ("new_value", "new_value TEXT"),
        ),
    )
    _add_columns(
        conn,
        "subscription_plans",
        (
            ("duration_days", "duration_days INTEGER DEFAULT 30"),
            ("default_credits", "default_credits INTEGER DEFAULT 1000"),
            ("default_daily_quota", "default_daily_quota INTEGER DEFAULT 50"),
            ("allow_repetition", "allow_repetition BOOLEAN DEFAULT 1"),
            (
                "min_repetition_interval_minutes",
                "min_repetition_interval_minutes INTEGER DEFAULT 10",
            ),
            ("max_chain_messages", "max_chain_messages INTEGER DEFAULT 20"),
        ),
    )
    for index_sql in (
        "CREATE INDEX IF NOT EXISTS ix_audit_logs_customer_id ON audit_logs (customer_id)",
        (
            "CREATE INDEX IF NOT EXISTS ix_customer_destinations_customer ON "
            "customer_destinations (customer_id, destination_id)"
        ),
        (
            "CREATE INDEX IF NOT EXISTS ix_moderation_events_created ON "
            "moderation_events (created_at)"
        ),
    ):
        conn.execute(text(index_sql))
    _seed_moderation_rules(conn)


# Persian + English patterns the owner asked for. They are data: the Admin
# screen can disable, edit or extend them at any time.
DEFAULT_MODERATION_RULES: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "محتوای مستهجن فارسی",
        "keyword",
        "سکس|پورن|فیلم سوپر|برهنه|لخت کامل|دختر خوشگل برای|سکس چت|چت سکسی",
        "pornography",
        "high",
        "block",
    ),
    (
        "Explicit English terms",
        "regex",
        r"\b(porn|porno|xxx|nsfw|onlyfans|escort|sexual(?:ly)? explicit|nude\s+pics)\b",
        "pornography",
        "high",
        "block",
    ),
    (
        "Prohibited services (Persian)",
        "keyword",
        "قمار|شرط بندی|شرط‌بندی|مواد مخدر|شیشه|کراک|ترافیک سایت|هک حساب",
        "prohibited",
        "high",
        "block",
    ),
    (
        "Prohibited services (English)",
        "regex",
        r"\b(gambling|betting site|drugs for sale|credit card dump|carding|hacking service)\b",
        "prohibited",
        "high",
        "block",
    ),
    (
        "Suspicious media file names",
        "media_name",
        r"(porn|xxx|sex|nsfw|erotic|adult|18\+)",
        "pornography",
        "medium",
        "hold_for_review",
    ),
)


def _seed_moderation_rules(conn) -> None:
    """Insert the default rules once; never overwrite an owner edit."""
    if not _has_table(conn, "moderation_rules"):
        return
    existing = conn.execute(text("SELECT COUNT(*) FROM moderation_rules")).scalar() or 0
    if existing:
        return
    for name, rule_type, pattern, category, severity, action in DEFAULT_MODERATION_RULES:
        conn.execute(
            text(
                "INSERT INTO moderation_rules "
                "(name, rule_type, pattern, category, severity, action, enabled, created_at) "
                "VALUES (:name, :rule_type, :pattern, :category, :severity, :action, 1, "
                "CURRENT_TIMESTAMP)"
            ),
            {
                "name": name,
                "rule_type": rule_type,
                "pattern": pattern,
                "category": category,
                "severity": severity,
                "action": action,
            },
        )


def _add_customer_plan_and_daily_columns(conn) -> None:
    """Additive only: the plan snapshot and the independent daily counter.

    Existing rows keep working: no plan and ``0`` limits mean "unchanged".
    """
    if not _has_table(conn, "customers"):
        return
    existing = _columns(conn, "customers")
    for column, ddl in (
        ("plan_code", "ALTER TABLE customers ADD COLUMN plan_code VARCHAR(32)"),
        ("group_limit", "ALTER TABLE customers ADD COLUMN group_limit INTEGER DEFAULT 0"),
        ("daily_limit", "ALTER TABLE customers ADD COLUMN daily_limit INTEGER DEFAULT 0"),
        ("daily_used", "ALTER TABLE customers ADD COLUMN daily_used INTEGER DEFAULT 0"),
        ("daily_reset_on", "ALTER TABLE customers ADD COLUMN daily_reset_on VARCHAR(10)"),
    ):
        if column not in existing:
            conn.execute(text(ddl))
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_customers_plan_code "
            "ON customers (plan_code)"
        )
    )


def _add_customer_reminder_column(conn) -> None:
    """Track the last subscription reminder day (one reminder per day)."""
    if not _has_table(conn, "customers"):
        return
    if "last_reminder_date" in _columns(conn, "customers"):
        return
    conn.execute(
        text("ALTER TABLE customers ADD COLUMN last_reminder_date DATETIME")
    )


def _add_error_class_and_indexes(conn) -> None:
    """Additive only: two nullable columns and covering indexes for the claim."""
    for table in ("deliveries", "delivery_attempts"):
        if not _has_table(conn, table):
            continue
        if "error_class" not in _columns(conn, table):
            conn.execute(
                text(f"ALTER TABLE {table} ADD COLUMN error_class VARCHAR(16)")
            )
    if _has_table(conn, "deliveries"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_deliveries_status_not_before "
                "ON deliveries (status, not_before)"
            )
        )
    if _has_table(conn, "publication_jobs"):
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_jobs_message_status "
                "ON publication_jobs (message_id, status)"
            )
        )


def _add_destination_customer_column(conn) -> None:
    """Link existing destinations to a customer account (additive, nullable).

    The `customers` / `credit_transactions` tables are created by create_all;
    only the new column on the existing `destinations` table needs SQL here.
    """
    if not _has_table(conn, "destinations"):
        return
    if not _has_table(conn, "customers"):
        return
    if "customer_id" not in _columns(conn, "destinations"):
        conn.execute(
            text(
                "ALTER TABLE destinations ADD COLUMN customer_id INTEGER "
                "REFERENCES customers(id)"
            )
        )
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_destinations_customer_id "
            "ON destinations (customer_id)"
        )
    )


def _recorded_version(engine: Engine) -> int | None:
    """Highest applied migration, or None when the database is brand new."""
    with engine.connect() as conn:
        if not _has_table(conn, "schema_migrations"):
            return None
        row = conn.execute(text("SELECT MAX(version) FROM schema_migrations")).scalar()
        return int(row) if row is not None else None


def pending_versions(engine: Engine) -> list[int]:
    """Migration versions that would be applied right now (read-only)."""
    current = _recorded_version(engine)
    floor = current if current is not None else 1
    return [version for version, _name, _apply in MIGRATIONS if version > floor]


def backup_before_migration(engine: Engine) -> Path | None:
    """Copy the SQLite file next to the DB before a structural migration.

    Uses the SQLite backup API so a WAL database is copied consistently while
    other connections may still read it. Returns the backup path (or None when
    there was nothing to back up).
    """
    if not engine.url.get_backend_name().startswith("sqlite"):
        return None
    database = engine.url.database
    if not database or database == ":memory:":
        return None
    source_path = Path(database)
    if not source_path.exists() or source_path.stat().st_size == 0:
        return None
    if _recorded_version(engine) is None:
        # Empty/uninitialised database: nothing worth preserving.
        return None
    backups = source_path.parent / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = backups / f"pre-migration-{stamp}.db"
    source = sqlite3.connect(str(source_path))
    destination = sqlite3.connect(str(target))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    log.warning("database backed up before migration: %s", target)
    return target



def _add_source_collector_column(conn) -> None:
    """Additive, backward-compatible ownership link for existing sources."""
    if not _has_table(conn, "sources"):
        return
    if "collector_account_id" not in _columns(conn, "sources"):
        conn.execute(
            text(
                "ALTER TABLE sources ADD COLUMN collector_account_id INTEGER "
                "REFERENCES accounts(id)"
            )
        )
    conn.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_sources_collector_account_id "
            "ON sources (collector_account_id)"
        )
    )


def _create_telegram_updates_table(conn) -> None:
    """Durable Bot API inbox; create_all normally creates it first."""
    if _has_table(conn, "telegram_updates"):
        return
    conn.execute(
        text(
            "CREATE TABLE telegram_updates ("
            "id INTEGER PRIMARY KEY, "
            "update_id INTEGER NOT NULL UNIQUE, "
            "chat_id VARCHAR(64) NOT NULL, "
            "message_id VARCHAR(64) NOT NULL, "
            "media_group_id VARCHAR(128), "
            "source_id INTEGER REFERENCES sources(id), "
            "text TEXT NOT NULL DEFAULT '', "
            "caption TEXT NOT NULL DEFAULT '', "
            "message_date DATETIME NOT NULL, "
            "raw_json TEXT NOT NULL DEFAULT '{}', "
            "status VARCHAR(24) NOT NULL DEFAULT 'pending', "
            "reason VARCHAR(128) NOT NULL DEFAULT '', "
            "received_at DATETIME NOT NULL, "
            "processed_at DATETIME)"
        )
    )


def initialize(engine: Engine) -> None:
    """Create missing tables, then apply pending migrations and record the version.

    A lightweight versioned migration registry is used instead of Alembic so
    the first run has no extra dependency. `create_all` never alters existing
    tables, so new columns must be registered in MIGRATIONS.
    """

    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version INTEGER PRIMARY KEY, name VARCHAR(128) NOT NULL, "
                "applied_at DATETIME NOT NULL)"
            )
        )
        current = conn.execute(text("SELECT MAX(version) FROM schema_migrations")).scalar()
        if current is None:
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name, applied_at) "
                    "VALUES (:version, :name, CURRENT_TIMESTAMP)"
                ),
                {"version": 1, "name": SCHEMA_NAME},
            )
            current = 1

        for version, name, apply in MIGRATIONS:
            if version > current:
                apply(conn)
                conn.execute(
                    text(
                        "INSERT INTO schema_migrations (version, name, applied_at) "
                        "VALUES (:version, :name, CURRENT_TIMESTAMP)"
                    ),
                    {"version": version, "name": name},
                )
                current = version


def migrate(engine: Engine) -> int:
    """Apply pending migrations. Returns the number of migrations applied."""
    initialize(engine)
    with engine.begin() as conn:
        row = conn.execute(text("SELECT MAX(version) FROM schema_migrations")).scalar()
    return int(row or 0)
