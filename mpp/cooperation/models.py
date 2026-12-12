"""Persistent tables of the cooperation module (owner, volunteers, groups, bots).

Design notes
------------
* A group is one task target. Its *status* is informational; the single source
  of truth for "who is working on it" is the partial unique index on
  ``coop_tasks`` (at most one open task per group, enforced by SQLite itself).
* Presence is tracked per (group, bot): adding a new bot later immediately makes
  every group incomplete again without touching any existing row.
* Nothing here stores a token: a bot row only points at the ``accounts`` row
  whose token lives encrypted in the credential store.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..database.clock import utcnow
from ..database.models import Base

# Status vocabularies. The panel and the bot use these exact values.
GROUP_STATUSES: tuple[str, ...] = (
    "waiting",
    "assigned",
    "in_progress",
    "completed",
    "needs_review",
    "failed",
    "disabled",
)
TASK_STATUSES: tuple[str, ...] = (
    "assigned",
    "in_progress",
    "needs_review",
    "completed",
    "failed",
    "expired",
    "cancelled",
)
OPEN_TASK_STATUSES: tuple[str, ...] = ("assigned", "in_progress", "needs_review")
BOT_STATUSES: tuple[str, ...] = ("missing", "verified", "unknown", "denied")

# Cells of the group x bot matrix (phase 2). ``coop_group_bots`` keeps its old
# four values; ``bot_group_memberships`` is the canonical table and adds the two
# states the owner asked for: a bot that was verified and then removed, and a
# group whose administrator keeps refusing the bot.
CELL_STATUSES: tuple[str, ...] = (
    "verified",          # عضو تأییدشده — getChatMember said so
    "missing",           # تأییدنشده — the bot is not inside the group
    "unknown",           # نامشخص — the API did not give a usable answer
    "bot_removed",       # ربات حذف‌شده — was verified, is not any more
    "unaddable",         # گروه غیرقابل‌افزودن — no openable invite link
    "needs_review",      # نیازمند بررسی مدیر — permission denied / no rights
)
CELL_STATUSES_FA: dict[str, str] = {
    "verified": "عضو تأییدشده",
    "missing": "تأییدنشده",
    "unknown": "نامشخص",
    "bot_removed": "ربات حذف‌شده",
    "unaddable": "گروه غیرقابل‌افزودن",
    "needs_review": "نیازمند بررسی مدیر",
}

# What kind of reference ``coop_groups.external_id`` holds. Only ``username``
# groups can be asked about before a bot joins; ``chat_id`` groups become
# answerable once the bot is inside.
ID_KINDS: tuple[str, ...] = ("username", "chat_id", "invite", "unknown")


def id_kind_of(external_id: str, invite_link: str = "") -> str:
    """How this group can be reached, and therefore verified.

    * ``username`` — ``@name``: Telegram answers ``getChatMember`` even before a
      bot joins.
    * ``chat_id`` — numeric id **with** an invite link: the volunteer can open
      the group, and the answer becomes usable once the bot is inside.
    * ``invite`` — only an invite hash: nobody can ask about the group, so no
      mission is created.
    * ``unknown`` — an empty or unusable value; the owner has to fix it.
    """
    value = (external_id or "").strip()
    link = (invite_link or "").strip()
    has_link = link.startswith("https://t.me/")
    if value.startswith("@"):
        return "username"
    if value.lstrip("-").isdigit():
        return "chat_id" if has_link else "unknown"
    if "t.me/+" in value or "t.me/joinchat/" in value:
        return "invite"
    if value.startswith("https://t.me/"):
        return "username"
    return "unknown"


class CooperationGroup(Base):
    """One Telegram group the collection wants its bots to be inside."""

    __tablename__ = "coop_groups"
    __table_args__ = (
        UniqueConstraint("platform", "external_id", name="uq_coop_group_target"),
        Index("ix_coop_groups_status", "status"),
        Index("ix_coop_groups_enabled", "enabled"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(32), default="telegram")
    external_id: Mapped[str] = mapped_column(String(256))
    title: Mapped[str] = mapped_column(String(512), default="")
    invite_link: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(24), default="waiting")
    source: Mapped[str] = mapped_column(String(24), default="panel")
    # Phase 2: how the group can be reached, how important it is, and when it
    # was last checked. ``id_kind`` decides whether a mission may be handed out
    # at all: a group nobody can open cannot be worked on.
    id_kind: Mapped[str] = mapped_column(String(16), default="unknown")
    priority: Mapped[int] = mapped_column(Integer, default=0)
    difficulty: Mapped[int] = mapped_column(Integer, default=1)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    assigned_helper_id: Mapped[int | None] = mapped_column(
        ForeignKey("coop_helpers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Soft delete: an unfinished or finished task keeps its group history even
    # after the owner removes the link from the working list.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class CooperationHelper(Base):
    """A volunteer, identified by their Telegram numeric user id."""

    __tablename__ = "coop_helpers"
    __table_args__ = (
        UniqueConstraint("telegram_user_id", name="uq_coop_helper_user"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_user_id: Mapped[str] = mapped_column(String(64))
    username: Mapped[str] = mapped_column(String(128), default="")
    full_name: Mapped[str] = mapped_column(String(256), default="")
    status: Mapped[str] = mapped_column(String(24), default="active")
    completed_tasks: Mapped[int] = mapped_column(Integer, default=0)
    rejected_tasks: Mapped[int] = mapped_column(Integer, default=0)
    last_request_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_active_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CooperationBot(Base):
    """A bot of the collection that must be present in every cooperation group."""

    __tablename__ = "coop_bots"
    __table_args__ = (
        UniqueConstraint("account_id", name="uq_coop_bot_account"),
        Index("ix_coop_bots_active", "active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True
    )
    bot_user_id: Mapped[str] = mapped_column(String(32), default="")
    username: Mapped[str] = mapped_column(String(256), default="")
    title: Mapped[str] = mapped_column(String(256), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # ok | invalid | unknown — set by a real getMe/getChatMember answer only.
    token_state: Mapped[str] = mapped_column(String(16), default="ok")
    last_error_code: Mapped[str] = mapped_column(String(64), default="")
    # What getMe said about joining groups; informational for the owner.
    can_join_groups: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CooperationGroupBot(Base):
    """Presence of one bot in one group (the real unit of "done")."""

    __tablename__ = "coop_group_bots"
    __table_args__ = (
        UniqueConstraint("group_id", "bot_id", name="uq_coop_group_bot"),
        Index("ix_coop_group_bots_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(
        ForeignKey("coop_groups.id", ondelete="CASCADE"), index=True
    )
    bot_id: Mapped[int] = mapped_column(
        ForeignKey("coop_bots.id", ondelete="CASCADE"), index=True
    )
    # missing | verified | unknown | denied
    status: Mapped[str] = mapped_column(String(16), default="missing")
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    checked_by: Mapped[str] = mapped_column(String(64), default="")
    note: Mapped[str] = mapped_column(String(300), default="")


class CooperationTask(Base):
    """One group handed to one volunteer, with the bots they must add."""

    __tablename__ = "coop_tasks"
    __table_args__ = (
        # At most one open task per group, enforced by the database: two
        # simultaneous "give me a task" requests can never receive the same
        # group, even from two processes.
        Index(
            "uq_coop_open_task_group",
            "group_id",
            unique=True,
            sqlite_where=text(
                "status IN ('assigned','in_progress','needs_review')"
            ),
        ),
        Index("ix_coop_tasks_helper_status", "helper_id", "status"),
        Index("ix_coop_tasks_status_deadline", "status", "deadline_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(
        ForeignKey("coop_groups.id", ondelete="CASCADE"), index=True
    )
    helper_id: Mapped[int] = mapped_column(
        ForeignKey("coop_helpers.id", ondelete="CASCADE"), index=True
    )
    bot_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(24), default="assigned")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    assigned_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Phase 2 canonical expiry. ``deadline_at`` is kept in step for older rows
    # and older readers; a release reads whichever one is set.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    release_reason: Mapped[str] = mapped_column(String(32), default="")
    score: Mapped[float] = mapped_column(default=0.0)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class CooperationEvent(Base):
    """Append-only activity history (owner actions and volunteer actions)."""

    __tablename__ = "coop_events"
    __table_args__ = (Index("ix_coop_events_created", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(24), default="task")
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor: Mapped[str] = mapped_column(String(64), default="system")
    action: Mapped[str] = mapped_column(String(64), default="")
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class BotGroupMembership(Base):
    """One cell of the group x bot matrix (phase 2).

    This is the canonical table: a cell is written only from a Bot API answer
    (or an explicit owner action), never from a volunteer's click. A missing
    row means "never checked", and the matrix engine treats it as incomplete.
    """

    __tablename__ = "bot_group_memberships"
    __table_args__ = (
        UniqueConstraint("group_id", "bot_id", name="uq_bot_group_membership"),
        Index("ix_bot_group_memberships_status", "status", "checked_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(
        ForeignKey("coop_groups.id", ondelete="CASCADE"), index=True
    )
    bot_id: Mapped[int] = mapped_column(
        ForeignKey("coop_bots.id", ondelete="CASCADE"), index=True
    )
    # verified | missing | unknown | bot_removed | unaddable | needs_review
    status: Mapped[str] = mapped_column(String(16), default="missing")
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str] = mapped_column(String(64), default="")
    last_error: Mapped[str] = mapped_column(String(300), default="")
    source: Mapped[str] = mapped_column(String(24), default="")
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    first_seen_missing_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MembershipCheck(Base):
    """Append-only record of one Bot API answer for one (group, bot)."""

    __tablename__ = "membership_checks"
    __table_args__ = (
        Index("ix_membership_checks_group", "group_id", "created_at"),
        Index("ix_membership_checks_bot", "bot_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("coop_groups.id", ondelete="CASCADE"), nullable=True
    )
    bot_id: Mapped[int | None] = mapped_column(
        ForeignKey("coop_bots.id", ondelete="CASCADE"), nullable=True
    )
    external_id: Mapped[str] = mapped_column(String(256), default="")
    status: Mapped[str] = mapped_column(String(16), default="unknown")
    source: Mapped[str] = mapped_column(String(24), default="")
    error_code: Mapped[str] = mapped_column(String(64), default="")
    error_text: Mapped[str] = mapped_column(String(300), default="")
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MembershipEvent(Base):
    """A membership change worth remembering (removal, refusal, flood wait)."""

    __tablename__ = "membership_events"
    __table_args__ = (Index("ix_membership_events_kind", "kind", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), default="")
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("coop_groups.id", ondelete="SET NULL"), nullable=True
    )
    bot_id: Mapped[int | None] = mapped_column(
        ForeignKey("coop_bots.id", ondelete="SET NULL"), nullable=True
    )
    actor: Mapped[str] = mapped_column(String(64), default="system")
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CooperationReport(Base):
    """A volunteer's claim about a group (phase 3).

    A report is **not** a verdict: the group only becomes ``needs_review`` until
    the owner decides. Nothing here disables a group by itself, and nothing here
    touches the membership matrix, which only a Bot API answer writes.
    """

    __tablename__ = "coop_reports"
    __table_args__ = (
        # The same volunteer cannot file the same claim twice for one mission.
        UniqueConstraint("task_id", "reason", name="uq_coop_report_task_reason"),
        Index("ix_coop_reports_status", "status", "created_at"),
        Index("ix_coop_reports_group", "group_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int | None] = mapped_column(
        ForeignKey("coop_tasks.id", ondelete="SET NULL"), nullable=True
    )
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("coop_groups.id", ondelete="SET NULL"), nullable=True
    )
    helper_id: Mapped[int | None] = mapped_column(
        ForeignKey("coop_helpers.id", ondelete="SET NULL"), nullable=True
    )
    telegram_user_id: Mapped[str] = mapped_column(String(64), default="")
    # refuses_bots | bad_link | admin_denied | other
    reason: Mapped[str] = mapped_column(String(32), default="other")
    note: Mapped[str] = mapped_column(String(300), default="")
    # open | accepted | dismissed
    status: Mapped[str] = mapped_column(String(16), default="open")
    decision: Mapped[str] = mapped_column(String(24), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_by: Mapped[str] = mapped_column(String(64), default="")


class CooperationNotification(Base):
    """One queued message for a volunteer or an admin (phase 2.5).

    ``dedupe_key`` is unique, so a repeated event can never send the same
    message twice. A row is written first and sent later from
    ``App._maintenance_loop``; a bot restart therefore loses no notice.
    """

    __tablename__ = "coop_notifications"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_coop_notification_key"),
        Index("ix_coop_notifications_state", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # helper | admin
    recipient_type: Mapped[str] = mapped_column(String(16), default="helper")
    telegram_user_id: Mapped[str] = mapped_column(String(64), default="")
    kind: Mapped[str] = mapped_column(String(32), default="")
    dedupe_key: Mapped[str] = mapped_column(String(160), default="")
    group_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    text: Mapped[str] = mapped_column(Text, default="")
    # pending | sent | failed | skipped (switch was off when it came due)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class MembershipAuditLog(Base):
    """Who changed what in the membership engine, and when (phase 5).

    Append-only and separate from ``audit_logs`` so a membership decision can be
    read without filtering the forwarding history. No secret is ever stored: a
    detail payload holds ids, counts and verdicts only.
    """

    __tablename__ = "membership_audit_logs"
    __table_args__ = (
        Index("ix_membership_audit_created", "created_at"),
        Index("ix_membership_audit_entity", "entity_type", "entity_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), default="system")
    action: Mapped[str] = mapped_column(String(64), default="")
    entity_type: Mapped[str] = mapped_column(String(24), default="group")
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    group_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bot_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    helper_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


COOP_MODELS: tuple[type[Base], ...] = (
    CooperationGroup,
    CooperationHelper,
    CooperationBot,
    CooperationGroupBot,
    CooperationTask,
    CooperationEvent,
    CooperationReport,
    CooperationNotification,
    BotGroupMembership,
    MembershipCheck,
    MembershipEvent,
    MembershipAuditLog,
)
