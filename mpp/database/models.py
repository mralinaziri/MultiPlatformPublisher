from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from .clock import utcnow


class Base(DeclarativeBase):
    pass


class SchemaMigration(Base):
    __tablename__ = "schema_migrations"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    applied_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Source(Base):
    __tablename__ = "sources"
    __table_args__ = (
        UniqueConstraint("platform", "external_id", name="uq_source_platform_external"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(32), index=True)
    external_id: Mapped[str] = mapped_column(String(256))
    title: Mapped[str] = mapped_column(String(512), default="")
    kind: Mapped[str] = mapped_column(String(32), default="channel")
    permission_status: Mapped[str] = mapped_column(String(16), default="unknown")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Which owner account is allowed to read this source. NULL keeps legacy
    # rows unassigned; the collector then uses telegram.collector_account_id.
    collector_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    checkpoint: Mapped[SourceCheckpoint | None] = relationship(back_populates="source")


class MediaAsset(Base):
    __tablename__ = "media_assets"

    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    mime_type: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    original_name: Mapped[str] = mapped_column(String(512), default="")
    storage_path: Mapped[str] = mapped_column(Text, default="")
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("source_id", "source_message_id", name="uq_message_source_external"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"), index=True)
    source_message_id: Mapped[str] = mapped_column(String(256))
    date: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    text: Mapped[str] = mapped_column(Text, default="")
    media_count: Mapped[int] = mapped_column(Integer, default=0)
    raw_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    source: Mapped[Source] = relationship()
    media_assets: Mapped[list[MediaAsset]] = relationship(
        secondary="message_media", order_by="MessageMedia.position"
    )


class MessageMedia(Base):
    __tablename__ = "message_media"
    __table_args__ = (
        UniqueConstraint("message_id", "media_asset_id", "position", name="uq_message_media_position"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), index=True)
    media_asset_id: Mapped[int] = mapped_column(ForeignKey("media_assets.id"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(32), index=True)
    label: Mapped[str] = mapped_column(String(256), default="")
    kind: Mapped[str] = mapped_column(String(16), default="bot")  # bot | user
    status: Mapped[str] = mapped_column(String(16), default="active")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Set when Telegram answers 429: only THIS account's queue is paused.
    flood_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Personal-session bookkeeping (never the session string itself: that is
    # encrypted in ``secrets`` and only the reference lives here).
    api_credential_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Optional per-session tunnel profile (v10). Null = use the global proxy.
    tunnel_profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    phone_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    session_status: Mapped[str | None] = mapped_column(String(24), nullable=True, default="unknown")
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    destinations: Mapped[list[Destination]] = relationship(back_populates="account")


class ApiCredential(Base):
    """One owner-created Telegram API ID / API Hash pair (hash encrypted)."""

    __tablename__ = "api_credentials"
    __table_args__ = (UniqueConstraint("label", name="uq_api_credential_label"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(128))
    api_id: Mapped[int] = mapped_column(Integer)
    api_hash_secret_ref: Mapped[str] = mapped_column(String(64), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TunnelProfile(Base):
    """A saved VLESS/VMess/Trojan profile; the URI itself is never stored here."""

    __tablename__ = "tunnel_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    protocol: Mapped[str] = mapped_column(String(16), default="vless")
    uri_secret_ref: Mapped[str] = mapped_column(String(64), default="")
    server_host: Mapped[str | None] = mapped_column(String(256), nullable=True)
    server_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    transport: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tls_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_connect: Mapped[bool] = mapped_column(Boolean, default=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_ping_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_status: Mapped[str] = mapped_column(String(24), default="disconnected")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class CustomerDestination(Base):
    """A destination group a customer selected (capped by the plan)."""

    __tablename__ = "customer_destinations"
    __table_args__ = (
        UniqueConstraint("customer_id", "destination_id", name="uq_customer_destination"),
        Index("ix_customer_destinations_active", "customer_id", "active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True
    )
    destination_id: Mapped[int] = mapped_column(
        ForeignKey("destinations.id", ondelete="CASCADE"), index=True
    )
    selected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    selection_method: Mapped[str] = mapped_column(String(24), default="manual")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class RepetitionChain(Base):
    """A customer's message chain (order is not fixed, duplicates are)."""

    __tablename__ = "repetition_chains"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(128), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=15)
    max_repetitions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    repetitions_completed: Mapped[int] = mapped_column(Integer, default=0)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class RepetitionMessage(Base):
    __tablename__ = "repetition_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    chain_id: Mapped[int] = mapped_column(
        ForeignKey("repetition_chains.id", ondelete="CASCADE"), index=True
    )
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True
    )
    text_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    send_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ModerationRule(Base):
    __tablename__ = "moderation_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    rule_type: Mapped[str] = mapped_column(String(24), default="keyword")
    pattern: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(64), default="prohibited")
    severity: Mapped[str] = mapped_column(String(16), default="high")
    action: Mapped[str] = mapped_column(String(16), default="block")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ModerationEvent(Base):
    __tablename__ = "moderation_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    message_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    classification: Mapped[str] = mapped_column(String(32), default="clean")
    action_taken: Mapped[str] = mapped_column(String(24), default="allow")
    category: Mapped[str] = mapped_column(String(64), default="")
    rule_triggered: Mapped[str | None] = mapped_column(String(128), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    content_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    admin_notified: Mapped[bool] = mapped_column(Boolean, default=True)
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Helper(Base):
    """A volunteer who adds the owner's bots to destination groups (HELP-2026)."""

    __tablename__ = "helpers"
    __table_args__ = (UniqueConstraint("telegram_user_id", name="uq_helper_telegram_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_user_id: Mapped[str] = mapped_column(String(64))
    username: Mapped[str | None] = mapped_column(String(128), nullable=True)
    full_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    promo_code: Mapped[str] = mapped_column(String(32), default="HELP-2026")
    completed_tasks_count: Mapped[int] = mapped_column(Integer, default=0)
    active_batch_number: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(24), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_active_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class HelperTask(Base):
    __tablename__ = "helper_tasks"
    __table_args__ = (
        UniqueConstraint("helper_id", "destination_id", name="uq_helper_task"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    helper_id: Mapped[int] = mapped_column(
        ForeignKey("helpers.id", ondelete="CASCADE"), index=True
    )
    destination_id: Mapped[int] = mapped_column(
        ForeignKey("destinations.id", ondelete="CASCADE"), index=True
    )
    batch_number: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(24), default="waiting")
    required_bot_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    verified_bot_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Bot(Base):
    __tablename__ = "bots"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), unique=True
    )
    username: Mapped[str] = mapped_column(String(256), default="")
    token_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, default=b"")
    # Telegram's own numeric bot id from getMe: the system-wide identity of a
    # bot, so the same bot can never be attached twice (two customers, two
    # slots, or a slot plus the bot manager).
    bot_user_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    # One-way fingerprint of the token: catches the same token re-entered under
    # another label without storing the secret anywhere else.
    token_sha256: Mapped[str] = mapped_column(String(64), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class BotAdmin(Base):
    """Extra manager IDs for one bot's menu (the owner IDs always apply)."""

    __tablename__ = "bot_admins"
    __table_args__ = (
        UniqueConstraint("account_id", "telegram_user_id", name="uq_bot_admin"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    telegram_user_id: Mapped[str] = mapped_column(String(32))
    added_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SubBotConfig(Base):
    """One owner-built sub-bot: its editable menu lives in JSON, never a token."""

    __tablename__ = "sub_bot_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), unique=True, index=True
    )
    bot_id: Mapped[str] = mapped_column(String(64), default="")
    username: Mapped[str] = mapped_column(String(256), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config_json: Mapped[str] = mapped_column(Text, default="{}")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_poll_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class PlatformConnection(Base):
    __tablename__ = "platform_connections"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(32), index=True)
    credentials_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, default=b"")
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Destination(Base):
    __tablename__ = "destinations"
    __table_args__ = (
        UniqueConstraint("platform", "external_id", name="uq_destination_platform_external"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(32), index=True)
    external_id: Mapped[str] = mapped_column(String(256))
    title: Mapped[str] = mapped_column(String(512), default="")
    kind: Mapped[str] = mapped_column(String(32), default="channel")  # channel | group
    assigned_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id"), nullable=True, index=True
    )
    accepted_source_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    story_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Group health and the bots that must be present (never credentials).
    chat_type: Mapped[str | None] = mapped_column(String(24), nullable=True, default="group")
    health_status: Mapped[str | None] = mapped_column(String(32), nullable=True, default="unverified")
    required_bot_ids_json: Mapped[str | None] = mapped_column(Text, nullable=True, default="[]")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    invite_link: Mapped[str | None] = mapped_column(Text, nullable=True)
    # A group offered to HELP-2026 volunteers (add the owner's bots to it).
    # Off by default: only groups the owner explicitly imports are handed out.
    helper_pool: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # Permission guard: how many times the last deliveries failed with a
    # membership/permission error. At the configured limit the row leaves the
    # send cycle (`enabled=False`) until a manager runs `unblock-destinations`.
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    blocked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Optional owner assignment: which customer pays for this group's forwards.
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    account: Mapped[Account | None] = relationship(back_populates="destinations")


class PublishRoute(Base):
    """One subscriber-defined bundle: a source channel and its destinations.

    A route is the unit the panel, desktop app and bot toggle. Legacy behaviour
    (``destinations.accepted_source_ids_json``) stays in force whenever no
    active route matches the incoming source, so existing installations keep
    publishing exactly as before after the upgrade.
    """

    __tablename__ = "publish_routes"
    __table_args__ = (
        Index("ix_publish_routes_enabled", "enabled"),
        Index("ix_publish_routes_customer", "customer_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(256), default="")
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id", ondelete="SET NULL"), nullable=True
    )
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # The channel as the subscriber typed it (@name, -100… or t.me/…). Kept even
    # when ``source_id`` is resolved so the route survives a source recreation.
    source_channel: Mapped[str] = mapped_column(String(256), default="")
    # channel_post | story — used for destinations whose own type is not set.
    publication_type: Mapped[str] = mapped_column(String(24), default="channel_post")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    destinations: Mapped[list[RouteDestination]] = relationship(
        back_populates="route",
        cascade="all, delete-orphan",
        order_by="RouteDestination.id",
    )


class RouteDestination(Base):
    """One ticked target inside a route (Telegram group, IG story, Rubika…)."""

    __tablename__ = "route_destinations"
    __table_args__ = (
        UniqueConstraint(
            "route_id", "platform", "destination_type", "external_id",
            name="uq_route_destination_target",
        ),
        Index("ix_route_destinations_health", "health_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    route_id: Mapped[int] = mapped_column(
        ForeignKey("publish_routes.id", ondelete="CASCADE"), index=True
    )
    # telegram | instagram | rubika
    platform: Mapped[str] = mapped_column(String(32), default="telegram")
    # channel | group | story
    destination_type: Mapped[str] = mapped_column(String(24), default="channel")
    external_id: Mapped[str] = mapped_column(String(256), default="")
    title: Mapped[str] = mapped_column(String(512), default="")
    # The queue only understands ``destinations`` rows; this is the materialised
    # target behind the route entry (kept in sync by PublishRouteService).
    destination_id: Mapped[int | None] = mapped_column(
        ForeignKey("destinations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    settings_json: Mapped[str] = mapped_column(Text, default="{}")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    health_status: Mapped[str] = mapped_column(String(32), default="unverified")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    route: Mapped[PublishRoute] = relationship(back_populates="destinations")


class PublicationRun(Base):
    __tablename__ = "publication_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    stats_json: Mapped[str] = mapped_column(Text, default="{}")


class PublicationJob(Base):
    __tablename__ = "publication_jobs"
    __table_args__ = (Index("ix_job_status_created", "status", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), index=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("publication_runs.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    message: Mapped[Message] = relationship()
    deliveries: Mapped[list[Delivery]] = relationship(back_populates="job")


class Delivery(Base):
    __tablename__ = "deliveries"
    __table_args__ = (
        UniqueConstraint(
            "job_id", "destination_id", "operation_type",
            name="uq_delivery_job_destination_operation",
        ),
        Index("ix_delivery_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("publication_jobs.id", ondelete="CASCADE"), index=True)
    destination_id: Mapped[int] = mapped_column(ForeignKey("destinations.id"), index=True)
    operation_type: Mapped[str] = mapped_column(String(16), default="channel_post")
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    # Automatic/manual recheck attempts for parked review rows. Bounded so a
    # permanently missing bot cannot keep the queue busy forever.
    review_retries: Mapped[int] = mapped_column(Integer, default=0)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # permanent | temporary | ambiguous (see core.error_policy)
    error_class: Mapped[str | None] = mapped_column(String(16), nullable=True)
    remote_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    not_before: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    job: Mapped[PublicationJob] = relationship(back_populates="deliveries")
    destination: Mapped[Destination] = relationship()
    attempts_log: Mapped[list[DeliveryAttempt]] = relationship(back_populates="delivery")


class DeliveryAttempt(Base):
    __tablename__ = "delivery_attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    delivery_id: Mapped[int] = mapped_column(
        ForeignKey("deliveries.id", ondelete="CASCADE"), index=True
    )
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    outcome: Mapped[str] = mapped_column(String(24), default="unknown")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # permanent | temporary | ambiguous; kept forever with the attempt history.
    error_class: Mapped[str | None] = mapped_column(String(16), nullable=True)
    remote_id: Mapped[str | None] = mapped_column(String(256), nullable=True)

    delivery: Mapped[Delivery] = relationship(back_populates="attempts_log")


class Link(Base):
    __tablename__ = "links"

    id: Mapped[int] = mapped_column(primary_key=True)
    normalized_url: Mapped[str] = mapped_column(String(1024), unique=True, index=True)
    chat_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    title: Mapped[str] = mapped_column(String(512), default="")
    member_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(24), default="discovered", index=True)
    joined_by_system: Mapped[bool] = mapped_column(Boolean, default=False)
    first_seen_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    memberships: Mapped[list[LinkMembership]] = relationship(back_populates="link")


class LinkMembership(Base):
    __tablename__ = "link_memberships"
    __table_args__ = (
        UniqueConstraint("link_id", "account_id", name="uq_link_account"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    link_id: Mapped[int] = mapped_column(ForeignKey("links.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    status: Mapped[str] = mapped_column(String(24), default="manual")
    joined_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    left_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    link: Mapped[Link] = relationship(back_populates="memberships")


class Contact(Base):
    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    display_name: Mapped[str] = mapped_column(String(256), default="")
    normalized_phone: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    dnt: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ContactSource(Base):
    __tablename__ = "contact_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(64), default="manual")
    detail: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Customer(Base):
    """A paying customer of the forwarding service (owner-managed record).

    Identity is an owner-chosen code plus the display name and contact the
    person shares during onboarding. Credentials are never stored here.
    """

    __tablename__ = "customers"
    __table_args__ = (UniqueConstraint("code", name="uq_customer_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), index=True)
    display_name: Mapped[str] = mapped_column(String(256), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|suspended
    # Remaining forwarding credits (can go negative; the owner tops it up).
    balance: Mapped[int] = mapped_column(Integer, default=0)
    # Usage quota per period; 0 = unlimited.
    quota_limit: Mapped[int] = mapped_column(Integer, default=0)
    quota_used: Mapped[int] = mapped_column(Integer, default=0)
    period_start: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    period_days: Mapped[int] = mapped_column(Integer, default=30)
    # Last day a "period is ending" reminder was queued (one per day max).
    last_reminder_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Last day an expiry DM (3-day / 1-day) was sent to the customer's Telegram.
    last_expiry_reminder_date: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    # Existing configured destination whose chat receives the balance notice.
    notify_destination_id: Mapped[int | None] = mapped_column(
        ForeignKey("destinations.id", ondelete="SET NULL"), nullable=True
    )
    # Subscription tier and the group limit it was assigned with (a snapshot:
    # editing the plan later never rewrites an existing customer silently).
    # 0 = no limit on either field.
    plan_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    group_limit: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    # Independent daily send quota. The counter belongs to the local day in
    # `daily_reset_on`; a new day starts it at zero (never carries work over).
    daily_limit: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    daily_used: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    daily_reset_on: Mapped[str | None] = mapped_column(String(10), nullable=True)
    daily_quota_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=True)
    # Telegram identity (only what the owner/panel supplies; never a session).
    telegram_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    telegram_username: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # The number the customer explicitly shared with the registration bot.
    # It is owner-visible contact data and is never used as the login session.
    phone_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Lifetime counters shown on the member screen.
    total_sent_count: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    consumed_credits: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    # Sending schedule of the customer's own batches.
    schedule_interval_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True, default=15)
    schedule_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=True)
    next_scheduled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    moderation_strikes: Mapped[int | None] = mapped_column(Integer, nullable=True, default=0)
    subscription_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Onboarding verdict (two bots + mandatory channel + consent). The engine
    # gate reads these two fields; a customer without a checklist is untouched.
    onboarding_required: Mapped[bool] = mapped_column(Boolean, default=False)
    onboarding_state: Mapped[str] = mapped_column(String(24), default="incomplete")
    # The subscriber's own read-only source channel (step 4 of the funnel).
    # ``verified`` means one of their bots was proven an admin there via
    # getChatMember; the engine collector still uses its configured account.
    source_channel_ref: Mapped[str | None] = mapped_column(String(256), nullable=True)
    source_channel_status: Mapped[str | None] = mapped_column(
        String(24), nullable=True, default=""
    )
    source_channel_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    transactions: Mapped[list[CreditTransaction]] = relationship(back_populates="customer")


class SubscriberOnboarding(Base):
    """The activation checklist of one subscriber (two bots + channel + consent).

    No token ever lives here: each slot points at the ``accounts``/``bots`` row
    that holds the encrypted token, and only the public getMe facts are copied
    so a screen never needs to decrypt anything. Status values are the
    documented state machine: incomplete | verifying | verified |
    needs_attention | suspended.
    """

    __tablename__ = "subscriber_onboarding"
    __table_args__ = (
        UniqueConstraint("customer_id", name="uq_onboarding_customer"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True
    )
    telegram_user_id: Mapped[str] = mapped_column(String(64), default="")
    # Explicit consent to attach the two bots and use them for the service.
    consent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    consent_actor: Mapped[str] = mapped_column(String(64), default="")
    consent_version: Mapped[str] = mapped_column(String(16), default="")
    slot1_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True
    )
    slot2_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True
    )
    slot1_bot_user_id: Mapped[str] = mapped_column(String(32), default="")
    slot2_bot_user_id: Mapped[str] = mapped_column(String(32), default="")
    slot1_username: Mapped[str] = mapped_column(String(256), default="")
    slot2_username: Mapped[str] = mapped_column(String(256), default="")
    slot1_first_name: Mapped[str] = mapped_column(String(256), default="")
    slot2_first_name: Mapped[str] = mapped_column(String(256), default="")
    slot1_can_join_groups: Mapped[bool] = mapped_column(Boolean, default=False)
    slot2_can_join_groups: Mapped[bool] = mapped_column(Boolean, default=False)
    slot1_can_read_all: Mapped[bool] = mapped_column(Boolean, default=False)
    slot2_can_read_all: Mapped[bool] = mapped_column(Boolean, default=False)
    slot1_status: Mapped[str] = mapped_column(String(24), default="incomplete")
    slot2_status: Mapped[str] = mapped_column(String(24), default="incomplete")
    slot1_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    slot2_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    slot1_last_error: Mapped[str] = mapped_column(String(300), default="")
    slot2_last_error: Mapped[str] = mapped_column(String(300), default="")
    channel_status: Mapped[str] = mapped_column(String(24), default="incomplete")
    channel_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    channel_error: Mapped[str] = mapped_column(String(300), default="")
    activated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class SubscriptionPlan(Base):
    """An owner-configured subscription tier: how many groups it may select.

    Rows are data (seeded once by ``PlansService.ensure_defaults``) so the
    30/40/50-group numbers are editable from the panel, never hardcoded.
    ``group_limit = 0`` means unlimited destinations for that tier.
    """

    __tablename__ = "subscription_plans"
    __table_args__ = (UniqueConstraint("code", name="uq_subscription_plan_code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    group_limit: Mapped[int] = mapped_column(Integer, default=0)
    # Monthly price shown in the customer bot; 0 means "ask support".
    price_toman: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str] = mapped_column(Text, default="")
    duration_days: Mapped[int | None] = mapped_column(Integer, nullable=True, default=30)
    default_credits: Mapped[int | None] = mapped_column(Integer, nullable=True, default=1000)
    default_daily_quota: Mapped[int | None] = mapped_column(Integer, nullable=True, default=50)
    allow_repetition: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=True)
    min_repetition_interval_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True, default=10)
    max_chain_messages: Mapped[int | None] = mapped_column(Integer, nullable=True, default=20)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class CreditTransaction(Base):
    """Append-only credit ledger. Debits are unique per delivery (idempotent)."""

    __tablename__ = "credit_transactions"
    __table_args__ = (
        UniqueConstraint("delivery_id", name="uq_credit_transaction_delivery"),
        Index("ix_credit_transaction_customer_created", "customer_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True
    )
    delivery_id: Mapped[int | None] = mapped_column(
        ForeignKey("deliveries.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(16), default="debit")  # credit|debit|adjustment
    amount: Mapped[int] = mapped_column(Integer, default=0)  # signed
    balance_after: Mapped[int] = mapped_column(Integer, default=0)
    quota_used_after: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(Text, default="")
    actor: Mapped[str] = mapped_column(String(64), default="system")
    # Customer notice delivery state (never silently dropped).
    notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    notify_error: Mapped[str] = mapped_column(String(256), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

    customer: Mapped[Customer] = relationship(back_populates="transactions")


class PaymentReceipt(Base):
    """A card-to-card receipt a customer sent for one plan.

The photo itself is never trusted: the row starts as ``pending`` and only an
owner decision (``approved`` / ``rejected``) moves it.  The Telegram
``file_id`` is enough to re-send the picture to the owner without storing the
bytes twice; ``file_path`` is the local copy when the download succeeded.
"""

    __tablename__ = "payment_receipts"
    __table_args__ = (
        Index("ix_payment_receipts_status", "status"),
        Index("ix_payment_receipts_customer_status", "customer_id", "status"),
        # One waiting receipt per customer, enforced by the database itself so
        # two concurrent submissions cannot both pass the read-then-insert check.
        Index(
            "uq_payment_receipt_pending",
            "customer_id",
            unique=True,
            sqlite_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="CASCADE"), index=True
    )
    plan_code: Mapped[str] = mapped_column(String(32), default="")
    plan_name: Mapped[str] = mapped_column(String(128), default="")
    amount_toman: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    telegram_user_id: Mapped[str] = mapped_column(String(64), default="")
    telegram_username: Mapped[str] = mapped_column(String(128), default="")
    full_name: Mapped[str] = mapped_column(String(256), default="")
    file_id: Mapped[str] = mapped_column(String(512), default="")
    file_unique_id: Mapped[str] = mapped_column(String(128), default="")
    file_path: Mapped[str] = mapped_column(Text, default="")
    chat_id: Mapped[str] = mapped_column(String(64), default="")
    message_id: Mapped[str] = mapped_column(String(64), default="")
    # The sub-bot the buyer used, so the decision goes back through that bot
    # (a customer of a sub-bot may never have opened the manager bot).
    source_account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    admin_chat_id: Mapped[str] = mapped_column(String(64), default="")
    admin_message_id: Mapped[str] = mapped_column(String(64), default="")
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by: Mapped[str] = mapped_column(String(64), default="")
    decision_note: Mapped[str] = mapped_column(String(512), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, default="null")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64), default="system")
    action: Mapped[str] = mapped_column(String(64), index=True)
    target_type: Mapped[str] = mapped_column(String(64), default="")
    target_id: Mapped[str] = mapped_column(String(64), default="")
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    # The admin change log needs the before/after values as columns too.
    customer_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    previous_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Backup(Base):
    __tablename__ = "backups"

    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(Text, default="")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    kind: Mapped[str] = mapped_column(String(16), default="manual")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class FormatterRule(Base):
    __tablename__ = "formatter_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    destination_id: Mapped[int | None] = mapped_column(
        ForeignKey("destinations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    platform: Mapped[str] = mapped_column(String(32), default="*")
    max_caption_len: Mapped[int] = mapped_column(Integer, default=4096)
    max_image_edge: Mapped[int] = mapped_column(Integer, default=10000)
    max_file_mb: Mapped[int] = mapped_column(Integer, default=20)
    allowed_mime_types_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SourceCheckpoint(Base):
    __tablename__ = "source_checkpoints"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), unique=True)
    last_message_id: Mapped[str] = mapped_column(String(256), default="")
    last_message_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    source: Mapped[Source] = relationship(back_populates="checkpoint")


class AccountRateLimit(Base):
    __tablename__ = "account_rate_limits"
    __table_args__ = (
        UniqueConstraint("account_id", "window_start", name="uq_account_window"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    window_start: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    count: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class MetricSample(Base):
    __tablename__ = "metrics"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), index=True)
    value: Mapped[float] = mapped_column(Float, default=0)
    labels_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class TelegramUpdate(Base):
    """Durable inbox for channel_post updates received by the manager bot."""

    __tablename__ = "telegram_updates"
    __table_args__ = (
        UniqueConstraint("update_id", name="uq_telegram_update_id"),
        Index("ix_telegram_updates_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    update_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    chat_id: Mapped[str] = mapped_column(String(64), index=True)
    message_id: Mapped[str] = mapped_column(String(64))
    media_group_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id"), nullable=True, index=True
    )
    text: Mapped[str] = mapped_column(Text, default="")
    caption: Mapped[str] = mapped_column(Text, default="")
    message_date: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    raw_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(24), default="pending")
    reason: Mapped[str] = mapped_column(String(128), default="")
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class SourceGap(Base):
    __tablename__ = "source_gaps"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    after_message_id: Mapped[str] = mapped_column(String(256), default="")
    before_message_id: Mapped[str] = mapped_column(String(256), default="")
    gap_size: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")


class ProcessedCloudJob(Base):
    """Local idempotency ledger for jobs delivered by the cloud layer.

    One ``job_id`` may only ever have one real effect. A re-delivered job whose
    row says ``done`` or ``unknown_result`` is reported again without being
    executed (ADR-007).
    """

    __tablename__ = "processed_cloud_jobs"

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(48), default="")
    state: Mapped[str] = mapped_column(String(24), default="running")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    result_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class HeavyDownloadTask(Base):
    """A heavy download the server could not run safely for the owner PC."""

    __tablename__ = "heavy_download_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str] = mapped_column(Text, default="")
    chat_id: Mapped[str] = mapped_column(String(64), default="")
    audio_only: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(24), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    worker: Mapped[str] = mapped_column(String(80), default="")
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


ALL_MODELS: tuple[type[Base], ...] = (
    SchemaMigration, Source, MediaAsset, Message, MessageMedia, Account, Bot,
    SubBotConfig, PlatformConnection, Destination, PublishRoute, RouteDestination,
    PublicationRun, PublicationJob, Delivery,
    DeliveryAttempt, Link, LinkMembership, Contact, ContactSource, Customer,
    SubscriberOnboarding, CreditTransaction, PaymentReceipt, Setting, AuditLog,
    Backup, FormatterRule,
    SourceCheckpoint,
    AccountRateLimit, MetricSample, SourceGap, TelegramUpdate,
    ProcessedCloudJob, HeavyDownloadTask,
)
