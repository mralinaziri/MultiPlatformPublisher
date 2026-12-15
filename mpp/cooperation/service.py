"""Cooperation service: groups, bots, volunteers, tasks and verification.

One request = one group + up to ``bots_per_task`` bots that are not confirmed
inside that group. Assignment is atomic at the storage layer (a partial unique
index on open tasks), so two volunteers asking at the same moment never get the
same group. Nothing here talks to the network except the injected verifier and
no token is ever stored, logged or returned.
"""

from __future__ import annotations

import json
import logging
import random
import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError

from ..database.clock import utcnow
from ..database.models import Account, Bot, Destination, Setting
from . import distribution
from .matrix import MembershipMatrix, upsert_presence
from .models import (
    BOT_STATUSES,
    OPEN_TASK_STATUSES,
    BotGroupMembership,
    CooperationBot,
    CooperationEvent,
    CooperationGroup,
    CooperationGroupBot,
    CooperationHelper,
    CooperationReport,
    CooperationTask,
    MembershipCheck,
    id_kind_of,
)
from .texts import REPORT_REASON_LABELS_FA

log = logging.getLogger(__name__)

SETTING_PREFIX = "coop."
DEFAULT_SETTINGS: dict[str, Any] = {
    # How many group links one request hands out (the owner asked for one).
    "batch_size": 1,
    # How many bots of the collection must be added per task.
    "bots_per_task": 2,
    # A task left unfinished this long is released to another volunteer.
    "task_timeout_minutes": 60,
    # Anti-spam: the same Telegram user cannot ask again this fast.
    "request_cooldown_seconds": 3,
    # --- phase 2: matrix + distribution ---------------------------------
    # How often one group is re-checked by the scheduled scan.
    "check_interval_hours": 24,
    # Bot API calls per minute for membership checks (rate limit).
    "scan_budget_per_minute": 60,
    # How many groups one maintenance tick may scan.
    "scan_groups_per_tick": 20,
    # Fairness caps for one volunteer.
    "max_open_tasks_per_helper": 2,
    "max_daily_tasks": 10,
    # Phase 2.5: queued notices. The owner's notices come from the loop.
    "notify_enabled": True,
    "notify_admin": True,
    # --- phase 5: intelligence and automation ---------------------------
    # The owner's narrowed domain: only groups that carry an invite link.
    "domain_invite_only": True,
    # Emergency stop: blocks new assignment and the periodic scan only. The
    # stored state (open missions, cells, history) is never touched.
    "emergency_stop": False,
    # Optional automatic assignment to the least loaded volunteer.
    "auto_reassign": False,
    # How often the health checker runs from the maintenance loop.
    "health_interval_minutes": 60,
    # One small batch per pass; the oldest check runs first.
    "health_batch_groups": 10,
    # The longest wait a Flood-Wait answer may impose on one cycle.
    "retry_wait_max_seconds": 300,
    # Priority weights (phase 1 table). Tunable without a code change.
    "w_missing_bots": 30.0,
    "w_priority": 20.0,
    "w_difficulty": 10.0,
    "w_staleness": 10.0,
    "w_wait": 15.0,
    "w_reports": -25.0,
    "w_helper_history": 10.0,
}

STATUS_LABELS_FA: dict[str, str] = {
    "waiting": "در انتظار انجام",
    "assigned": "تخصیص داده‌شده",
    "in_progress": "در حال انجام",
    "completed": "تکمیل‌شده",
    "needs_review": "نیازمند بررسی",
    "failed": "ناموفق",
    "disabled": "غیرفعال",
    "expired": "منقضی",
    "cancelled": "رها‌شده",
}


def _as_datetime(value: Any) -> datetime | None:
    """SQLite hands back strings for some queries; take either form."""
    if value is None or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


class CooperationError(ValueError):
    """Owner- or volunteer-facing validation error."""


def parse_group_identifier(raw: str) -> tuple[str, str]:
    """Turn one pasted line into ``(external_id, invite_link)``.

    ``@name`` and a public ``t.me/name`` become the public reference the Bot API
    can check; ``t.me/+hash`` and ``t.me/joinchat/hash`` become an invite link;
    a numeric ``-100…`` is a chat id. ``t.me/c/…`` is member-only and is refused:
    a volunteer could never open it, so it must not look workable.
    """
    value = (raw or "").strip().strip("\"'").strip()
    value = " ".join(value.split())
    if not value:
        raise CooperationError("شناسه خالی است")
    lowered = value.lower()
    if "t.me/" in lowered or "telegram.me/" in lowered:
        rest = re.split(r"t(?:elegram)?\.me/", value, maxsplit=1, flags=re.IGNORECASE)[1]
        segments = [seg for seg in rest.split("?", 1)[0].split("/") if seg]
        if not segments:
            raise CooperationError("لینک ناقص است")
        head = segments[0]
        if head.lower() == "joinchat" and len(segments) > 1:
            return "", f"https://t.me/+{segments[1]}"
        if head.startswith("+") and len(head) > 1:
            return "", f"https://t.me/{head}"
        if head.lower() in {"c", "s"}:
            raise CooperationError(
                "این لینک خصوصی است و برای بررسی عضویت کار نمی‌کند؛ «@نام» یا آیدی عددی بفرست"
            )
        return f"@{head}", ""
    if value.startswith("@"):
        name = value[1:].strip()
        if not re.fullmatch(r"[A-Za-z0-9_]{3,64}", name):
            raise CooperationError("نام کاربری معتبر نیست")
        return f"@{name}", ""
    if re.fullmatch(r"-?\d{5,}", value):
        return value, ""
    raise CooperationError(
        "فقط @نام، لینک عمومی t.me یا آیدی عددی قابل استفاده است"
    )


class _VerifierProxy:
    """The matrix asks whoever is attached right now.

    The verifier is injected by ``App`` (and by tests), so the matrix is built
    once and still sees the current object.
    """

    def __init__(self, service: "CooperationService") -> None:
        self._service = service

    def _target(self):
        verifier = self._service.verifier
        if verifier is None:
            raise CooperationError(
                "بررسی عضویت ممکن نیست: بررسی‌کنندهٔ تلگرام تنظیم نشده است"
            )
        return verifier

    def verify_bot(self, external_id: str, bot: dict[str, Any]) -> dict[str, Any]:
        target = self._target()
        richer = getattr(target, "verify_bot", None)
        if callable(richer):
            return richer(external_id, bot)
        answer = (target.verify_group(external_id, [bot]) or {}).get(int(bot["id"]))
        return dict(answer or {"status": "unknown", "error": "پاسخی نیامد"})

    def verify_group(self, external_id: str, bots: list[dict[str, Any]]):
        return self._target().verify_group(external_id, bots)

    def check_chat(self, external_id: str, bot: dict[str, Any]) -> dict[str, Any]:
        """getChat, only when the attached verifier can do it."""
        check = getattr(self._target(), "check_chat", None)
        if callable(check):
            return check(external_id, bot)
        return {"status": "skipped"}


class CooperationService:
    def __init__(self, db, state=None, *, clock=None) -> None:
        self.db = db
        self.state = state
        self.clock = clock or utcnow
        # Set by ``App`` right after construction (and by tests that need it).
        self.verifier = None
        # ``CooperationNotifier`` is attached by ``App``: notices are queued by
        # the service and delivered from the maintenance loop, never inline.
        self.notifier = None
        self.matrix = MembershipMatrix(
            db, _VerifierProxy(self), clock=self.clock, settings=self.setting
        )

    # ------------------------------------------------------------- plumbing
    def _now(self) -> datetime:
        value = self.clock()
        return value.replace(microsecond=0) if isinstance(value, datetime) else value

    def _audit(self, actor: str, action: str, entity_type: str,
               entity_id: Any = "", detail: dict[str, Any] | None = None) -> None:
        payload = {"cooperation": True, **(detail or {})}
        with self.db.session() as session:
            session.add(
                CooperationEvent(
                    entity_type=entity_type,
                    entity_id=int(entity_id) if str(entity_id or "").isdigit() else None,
                    actor=str(actor or "system")[:64],
                    action=action[:64],
                    detail_json=json.dumps(payload, ensure_ascii=False, default=str),
                )
            )
            session.commit()
        if self.state is not None:
            try:
                self.state.audit(actor, action, entity_type, entity_id, payload)
            except Exception:  # noqa: BLE001 - history must never break a task
                log.debug("cooperation audit mirror failed", exc_info=True)

    # -------------------------------------------------------------- settings
    def setting(self, key: str, default: Any = None) -> Any:
        with self.db.session() as session:
            row = session.get(Setting, SETTING_PREFIX + key)
            if row is None:
                return DEFAULT_SETTINGS.get(key, default)
            try:
                return json.loads(row.value_json)
            except (TypeError, json.JSONDecodeError):
                return DEFAULT_SETTINGS.get(key, default)

    def set_setting(self, key: str, value: Any, *, actor: str = "manager") -> Any:
        if key not in DEFAULT_SETTINGS:
            raise CooperationError("تنظیم ناشناخته است")
        if key in {"batch_size", "bots_per_task"}:
            value = max(1, min(int(value), 10))
        elif key == "task_timeout_minutes":
            value = max(5, min(int(value), 24 * 60))
        elif key == "request_cooldown_seconds":
            value = max(0, min(int(value), 3600))
        with self.db.session() as session:
            row = session.get(Setting, SETTING_PREFIX + key)
            encoded = json.dumps(value)
            if row is None:
                session.add(Setting(key=SETTING_PREFIX + key, value_json=encoded))
            else:
                row.value_json = encoded
                row.updated_at = self._now()
            session.commit()
        self._audit(actor, "coop_setting", "setting", 0, {"key": key, "value": value})
        return value

    def settings(self) -> dict[str, Any]:
        return {key: self.setting(key) for key in DEFAULT_SETTINGS}

    # ------------------------------------------------------------- phase 5
    def domain_invite_only(self) -> bool:
        """True when only invite-link groups are in the working domain."""
        return bool(self.setting("domain_invite_only", True))

    def emergency_stop_active(self) -> bool:
        """True blocks new assignment and the periodic scan; nothing else."""
        return bool(self.setting("emergency_stop", False))

    def auto_reassign_enabled(self) -> bool:
        return bool(self.setting("auto_reassign", False))

    # ----------------------------------------------------------------- groups
    def sync_bots(self) -> dict[str, int]:
        """Refresh the collection's bot list from the managed bot accounts.

        Called on start and from the panel, so a bot added or disabled later is
        picked up without restarting anything.
        """
        created = updated = skipped = 0
        with self.db.session() as session:
            accounts = (
                session.query(Account)
                .filter(Account.platform == "telegram", Account.kind == "bot")
                .order_by(Account.id)
                .all()
            )
            for account in accounts:
                bot = session.query(Bot).filter(Bot.account_id == account.id).first()
                if bot is None or not bot.token_ciphertext:
                    skipped += 1
                    continue
                row = (
                    session.query(CooperationBot)
                    .filter(CooperationBot.account_id == account.id)
                    .first()
                )
                if row is None:
                    session.add(
                        CooperationBot(
                            account_id=int(account.id),
                            bot_user_id=str(bot.bot_user_id or ""),
                            username=str(bot.username or account.label or ""),
                            title=str(account.label or bot.username or ""),
                            active=bool(account.enabled),
                        )
                    )
                    created += 1
                else:
                    row.bot_user_id = str(bot.bot_user_id or row.bot_user_id or "")
                    row.username = str(bot.username or row.username or "")
                    row.title = str(account.label or row.title or "")
                    # Disabling the bot account always disables it here; an
                    # owner re-enable in this panel is never overwritten.
                    if not account.enabled:
                        row.active = False
                    updated += 1
            session.commit()
        # A bot added later must be inside every group too: previously
        # completed groups become work again, without touching any task row.
        reopened = 0
        with self.db.session() as session:
            bots = self._active_bots(session)
            completed = (
                session.query(CooperationGroup)
                .filter(
                    CooperationGroup.status == "completed",
                    CooperationGroup.deleted_at.is_(None),
                )
                .all()
            )
            for group in completed:
                if self._missing_bots(session, int(group.id), bots):
                    group.status = "waiting"
                    group.assigned_helper_id = None
                    group.assigned_at = None
                    reopened += 1
            session.commit()
        return {
            "created": created, "updated": updated, "skipped": skipped,
            "reopened": reopened,
        }

    def sync_from_helper_pool(self, *, actor: str = "system") -> dict[str, int]:
        """Import the owner's HELP-2026 list (``destinations.helper_pool``)."""
        imported = existing = 0
        with self.db.session() as session:
            rows = (
                session.query(Destination)
                .filter(Destination.helper_pool.is_(True))
                .order_by(Destination.id)
                .all()
            )
            for destination in rows:
                external_id = str(destination.external_id or "").strip()
                if not external_id:
                    continue
                platform = str(destination.platform or "telegram")
                group = (
                    session.query(CooperationGroup)
                    .filter(
                        CooperationGroup.platform == platform,
                        CooperationGroup.external_id == external_id,
                    )
                    .first()
                )
                if group is None:
                    session.add(
                        CooperationGroup(
                            platform=platform,
                            external_id=external_id,
                            title=str(destination.title or external_id),
                            invite_link=str(destination.invite_link or ""),
                            enabled=bool(destination.enabled),
                            status="waiting",
                            source="helper_pool",
                            id_kind=id_kind_of(
                                external_id, str(destination.invite_link or "")
                            ),
                        )
                    )
                    imported += 1
                else:
                    if not group.title or group.title == group.external_id:
                        group.title = str(destination.title or group.title)
                    if not group.invite_link and destination.invite_link:
                        group.invite_link = str(destination.invite_link)
                    # The owner may have added an invite link since the import:
                    # the kind is re-derived so the group can become workable.
                    group.id_kind = id_kind_of(
                        group.external_id, group.invite_link or ""
                    )
                    if group.deleted_at is not None:
                        # The owner put it back in the forwarding panel list.
                        group.deleted_at = None
                        group.enabled = bool(destination.enabled)
                        if group.status == "disabled":
                            group.status = "waiting"
                    existing += 1
            session.commit()
        if imported:
            self._audit(actor, "coop_groups_imported", "group", 0, {"count": imported})
        return {"imported": imported, "existing": existing}

    def add_groups(self, rows: list[dict[str, Any]], *, actor: str = "manager") -> dict[str, Any]:
        """Add parsed groups. ``external_id`` is the duplicate key."""
        imported: list[dict[str, Any]] = []
        duplicates: list[str] = []
        errors: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            external_id = str(row.get("external_id") or "").strip()
            if not external_id:
                errors.append({"value": row.get("title", ""), "error": "شناسهٔ گروه خالی است"})
                continue
            if external_id in seen:
                duplicates.append(external_id)
                continue
            seen.add(external_id)
            with self.db.session() as session:
                group = (
                    session.query(CooperationGroup)
                    .filter(
                        CooperationGroup.platform == "telegram",
                        CooperationGroup.external_id == external_id,
                    )
                    .first()
                )
                if group is not None:
                    duplicates.append(external_id)
                    continue
                group = CooperationGroup(
                    platform="telegram",
                    external_id=external_id,
                    title=str(row.get("title") or external_id)[:512],
                    invite_link=str(row.get("invite_link") or ""),
                    enabled=True,
                    status="waiting",
                    source=str(row.get("source") or "panel"),
                    id_kind=id_kind_of(
                        external_id, str(row.get("invite_link") or "")
                    ),
                )
                session.add(group)
                session.commit()
                imported.append(
                    {"id": int(group.id), "external_id": external_id, "title": group.title}
                )
        if imported:
            self._audit(
                actor, "coop_group_added", "group", 0,
                {"count": len(imported), "ids": [row["id"] for row in imported]},
            )
        return {"imported": imported, "duplicates": duplicates, "errors": errors}

    def update_group(self, group_id: int, *, title: str | None = None,
                     invite_link: str | None = None, actor: str = "manager") -> dict[str, Any]:
        with self.db.session() as session:
            group = session.get(CooperationGroup, int(group_id))
            if group is None or group.deleted_at is not None:
                raise CooperationError("گروه پیدا نشد")
            if title is not None:
                group.title = title.strip()[:512] or group.external_id
            if invite_link is not None:
                group.invite_link = invite_link.strip()
            group.id_kind = id_kind_of(group.external_id, group.invite_link or "")
            session.commit()
            row = self._group_row(group, session)
        self._audit(actor, "coop_group_updated", "group", group_id,
                    {"title": row["title"], "invite_link": bool(row["invite_link"])})
        return row

    def delete_group(self, group_id: int, *, actor: str = "manager") -> bool:
        """Soft delete: history (tasks, events) is kept exactly as it was."""
        with self.db.session() as session:
            group = session.get(CooperationGroup, int(group_id))
            if group is None or group.deleted_at is not None:
                return False
            group.deleted_at = self._now()
            group.enabled = False
            group.status = "disabled"
            group.assigned_helper_id = None
            self._close_open_tasks(session, group.id, "cancelled",
                                   "گروه از فهرست حذف شد")
            session.commit()
        self._audit(actor, "coop_group_deleted", "group", group_id, {})
        return True

    def set_group_enabled(self, group_id: int, enabled: bool,
                          *, actor: str = "manager") -> bool:
        with self.db.session() as session:
            group = session.get(CooperationGroup, int(group_id))
            if group is None or group.deleted_at is not None:
                raise CooperationError("گروه پیدا نشد")
            group.enabled = bool(enabled)
            if not enabled:
                group.status = "disabled"
                group.assigned_helper_id = None
                self._close_open_tasks(session, group.id, "cancelled",
                                       "گروه غیرفعال شد")
            elif group.status == "disabled":
                group.status = "completed" if self._all_bots_verified(session, group.id) else "waiting"
            session.commit()
        self._audit(actor, "coop_group_enabled", "group", group_id,
                    {"enabled": bool(enabled)})
        return True

    def recycle_group(self, group_id: int, *, reset_presence: bool = False,
                      actor: str = "manager") -> dict[str, Any]:
        """Put a group back in the queue (owner's «بازگرداندن به فهرست وظایف»)."""
        with self.db.session() as session:
            group = session.get(CooperationGroup, int(group_id))
            if group is None or group.deleted_at is not None:
                raise CooperationError("گروه پیدا نشد")
            self._close_open_tasks(session, group.id, "cancelled",
                                   "مدیر گروه را به فهرست بازگرداند")
            if reset_presence:
                session.query(CooperationGroupBot).filter(
                    CooperationGroupBot.group_id == group.id
                ).delete(synchronize_session=False)
                session.query(BotGroupMembership).filter(
                    BotGroupMembership.group_id == group.id
                ).delete(synchronize_session=False)
            group.enabled = True
            group.assigned_helper_id = None
            group.assigned_at = None
            group.completed_at = None
            group.last_error = None
            group.status = "waiting"
            session.commit()
        self._audit(actor, "coop_group_recycled", "group", group_id,
                    {"reset_presence": bool(reset_presence)})
        return {"id": int(group_id), "status": "waiting"}

    # ------------------------------------------------------------------- bots
    def list_bots(self) -> list[dict[str, Any]]:
        with self.db.session() as session:
            bots = session.query(CooperationBot).order_by(CooperationBot.id).all()
            counts = dict(
                session.query(
                    CooperationGroupBot.bot_id, func.count(CooperationGroupBot.id)
                )
                .filter(CooperationGroupBot.status == "verified")
                .group_by(CooperationGroupBot.bot_id)
                .all()
            )
            return [
                {
                    "id": int(bot.id),
                    "account_id": bot.account_id,
                    "username": bot.username,
                    "bot_user_id": bot.bot_user_id,
                    "title": bot.title or bot.username,
                    "active": bool(bot.active),
                    "verified_groups": int(counts.get(bot.id, 0)),
                    "last_error": bot.last_error or "",
                }
                for bot in bots
            ]

    def set_bot_active(self, bot_id: int, active: bool,
                       *, actor: str = "manager") -> bool:
        with self.db.session() as session:
            bot = session.get(CooperationBot, int(bot_id))
            if bot is None:
                raise CooperationError("ربات پیدا نشد")
            bot.active = bool(active)
            session.commit()
            username = bot.username
        self._audit(actor, "coop_bot_active", "bot", bot_id,
                    {"active": bool(active), "username": username})
        return True

    # --------------------------------------------------------------- helpers
    def register_helper(self, telegram_user_id: Any, *, username: str = "",
                        full_name: str = "") -> dict[str, Any]:
        user_id = str(telegram_user_id or "").strip()
        if not user_id.isdigit():
            raise CooperationError("شناسهٔ عددی تلگرام لازم است")
        with self.db.session() as session:
            helper = (
                session.query(CooperationHelper)
                .filter(CooperationHelper.telegram_user_id == user_id)
                .first()
            )
            created = helper is None
            if helper is None:
                helper = CooperationHelper(
                    telegram_user_id=user_id,
                    username=username or "",
                    full_name=full_name or "",
                )
                session.add(helper)
            else:
                helper.last_active_at = self._now()
                if username:
                    helper.username = username
                if full_name:
                    helper.full_name = full_name
            session.commit()
            row = self._helper_row(helper)
            row["created"] = created
        if created:
            self._audit("helper", "coop_helper_registered", "helper", row["id"],
                        {"telegram_user_id": user_id})
        return row

    # ----------------------------------------------------------- assignment
    def _active_bots(self, session) -> list[dict[str, Any]]:
        rows = (
            session.query(CooperationBot)
            .filter(CooperationBot.active.is_(True))
            # Phase 5: a rejected token takes no new mission until it is fixed.
            .filter(CooperationBot.token_state != "invalid")
            .order_by(CooperationBot.id)
            .all()
        )
        return [
            {
                "id": int(bot.id),
                "account_id": bot.account_id,
                "username": bot.username,
                "bot_user_id": bot.bot_user_id,
            }
            for bot in rows
        ]

    def _presence(self, session, group_ids: list[int]) -> dict[tuple[int, int], str]:
        if not group_ids:
            return {}
        # Canonical cell table since migration 32. A missing row means "never
        # checked", which counts as not verified: the group stays incomplete.
        rows = (
            session.query(
                BotGroupMembership.group_id,
                BotGroupMembership.bot_id,
                BotGroupMembership.status,
            )
            .filter(BotGroupMembership.group_id.in_(group_ids))
            .all()
        )
        return {(int(g), int(b)): str(status) for g, b, status in rows}

    def _missing_bots(self, session, group_id: int,
                      bots: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        bots = bots if bots is not None else self._active_bots(session)
        presence = self._presence(session, [group_id])
        return [bot for bot in bots if presence.get((group_id, bot["id"])) != "verified"]

    def _all_bots_verified(self, session, group_id: int) -> bool:
        bots = self._active_bots(session)
        if not bots:
            return False
        return not self._missing_bots(session, group_id, bots)

    def _free_group_ids(self, session, limit: int = 25) -> list[int]:
        """Free groups, best first, ordered by the phase-2 priority score.

        A group qualifies only when it is enabled, has no open task, is not
        completed and has a way in (username or invite link). A group whose bots
        are all verified is left alone, so an existing membership is never handed
        out again as work.
        """
        rows = session.execute(
            text(
                "SELECT g.id, g.priority, g.difficulty, g.created_at, g.last_checked_at, "
                "  (SELECT COUNT(*) FROM coop_bots b WHERE b.active = 1) AS total_bots, "
                "  (SELECT COUNT(*) FROM coop_bots b WHERE b.active = 1 AND NOT EXISTS ("
                "     SELECT 1 FROM bot_group_memberships m "
                "     WHERE m.group_id = g.id AND m.bot_id = b.id AND m.status = 'verified'"
                "  )) AS missing_bots "
                "FROM coop_groups g "
                "WHERE g.enabled = 1 AND g.deleted_at IS NULL "
                "AND g.status IN ('waiting','failed') "
                "AND g.id_kind IN ('username','chat_id') "
                "AND NOT EXISTS ("
                "  SELECT 1 FROM coop_tasks t WHERE t.group_id = g.id "
                "  AND t.status IN ('assigned','in_progress','needs_review')"
                ")"
                "LIMIT :scan"
            ),
            {"scan": max(int(limit) * 8, 50)},
        ).fetchall()
        now = self._now()
        candidates: list[distribution.Candidate] = []
        for row in rows:
            missing = int(row[6] or 0)
            total = int(row[5] or 0)
            if not total or not missing:
                continue
            waited = _as_datetime(row[3])
            checked = _as_datetime(row[4])
            candidates.append(
                distribution.Candidate(
                    group_id=int(row[0]),
                    missing_bots=missing,
                    total_bots=total,
                    priority=int(row[1] or 0),
                    difficulty=int(row[2] or 1),
                    stale_hours=(
                        max(0.0, (now - checked).total_seconds() / 3600.0)
                        if checked is not None else 168.0
                    ),
                    wait_hours=(
                        max(0.0, (now - waited).total_seconds() / 3600.0)
                        if waited is not None else 0.0
                    ),
                    # Reports arrive in phase 3; until then nothing pushes a
                    # group down for a claim nobody has made.
                    open_reports=0,
                )
            )
        weights = {
            key: self.setting(key) for key in distribution.DEFAULT_WEIGHTS
        }
        ordered = distribution.order(candidates, weights)
        return [candidate.group_id for candidate in ordered[: int(limit)]]

    def _assign(self, helper_id: int, *, actor: str = "helper",
                exclude_group_id: int | None = None) -> dict[str, Any] | None:
        """Atomically pick one free group and create its task.

        The partial unique index on open tasks is the arbiter: a losing
        concurrent insert raises ``IntegrityError`` and the loop simply tries
        the next random group.
        """
        # Phase 5: the emergency stop blocks new missions only. Every stored
        # open mission, its helper and its deadline stay exactly as they are.
        if self.emergency_stop_active():
            return {"state": "stopped"}
        # The cap also holds on the path that hands out the next mission right
        # after a successful check: a volunteer with an open mission gets none.
        allowed, reason = self._helper_has_room(int(helper_id))
        if not allowed:
            return {"state": reason}
        bots_per_task = int(self.setting("bots_per_task"))
        timeout = int(self.setting("task_timeout_minutes"))
        for _attempt in range(12):
            with self.db.session() as session:
                candidates = [
                    group_id for group_id in self._free_group_ids(session)
                    if group_id != exclude_group_id
                ]
                if not candidates:
                    return None
                bots = self._active_bots(session)
                if not bots:
                    return {"state": "no_bots"}
                chosen = None
                for group_id in candidates:
                    missing = self._missing_bots(session, group_id, bots)
                    if not missing:
                        # Nothing left for this group: it is complete.
                        group = session.get(CooperationGroup, group_id)
                        if group is not None:
                            group.status = "completed"
                            group.completed_at = group.completed_at or self._now()
                            group.assigned_helper_id = None
                        session.commit()
                        continue
                    chosen = (group_id, missing)
                    break
                if chosen is None:
                    return None
                group_id, missing = chosen
                random.shuffle(missing)
                picked = missing[:bots_per_task]
                group = session.get(CooperationGroup, group_id)
                if group is None:
                    continue
                expires_at = self._now() + timedelta(minutes=timeout)
                try:
                    task = CooperationTask(
                        group_id=group_id,
                        helper_id=int(helper_id),
                        bot_ids_json=json.dumps([bot["id"] for bot in picked]),
                        status="assigned",
                        assigned_at=self._now(),
                        # Both fields carry the same moment: ``expires_at`` is the
                        # phase-2 name, ``deadline_at`` keeps older readers right.
                        deadline_at=expires_at,
                        expires_at=expires_at,
                        score=distribution.score(
                            distribution.Candidate(
                                group_id=group_id,
                                missing_bots=len(missing),
                                total_bots=len(bots),
                                priority=int(group.priority or 0),
                                difficulty=int(group.difficulty or 1),
                            )
                        ),
                    )
                    session.add(task)
                    session.flush()
                    group.status = "assigned"
                    group.assigned_helper_id = int(helper_id)
                    group.assigned_at = task.assigned_at
                    group.last_error = None
                    session.commit()
                    task_id = int(task.id)
                except IntegrityError:
                    session.rollback()
                    continue
                payload = self.task(task_id)
                break
        else:
            return None
        self._audit(actor, "coop_task_assigned", "task", payload["id"],
                    {"group_id": payload["group_id"], "bots": [b["id"] for b in payload["bots"]]})
        return {"state": "task", "task": payload}

    def _close_open_tasks(self, session, group_id: int, status: str, note: str) -> int:
        rows = (
            session.query(CooperationTask)
            .filter(
                CooperationTask.group_id == int(group_id),
                CooperationTask.status.in_(OPEN_TASK_STATUSES),
            )
            .all()
        )
        for task in rows:
            task.status = status
            task.finished_at = self._now()
            task.last_error = note
        return len(rows)

    def request_task(self, telegram_user_id: Any, *, next_task: bool = False,
                     username: str = "", full_name: str = "",
                     actor: str = "helper") -> dict[str, Any]:
        """The volunteer's «شروع همکاری» / «وظیفهٔ بعدی» action."""
        helper = self.register_helper(
            telegram_user_id, username=username, full_name=full_name
        )
        if helper.get("status") == "blocked":
            return {"state": "blocked"}
        if self.emergency_stop_active():
            # The volunteer keeps whatever mission they already hold.
            return {"state": "stopped", "helper": helper}
        self.release_expired()
        cooldown = int(self.setting("request_cooldown_seconds"))
        with self.db.session() as session:
            row = session.get(CooperationHelper, helper["id"])
            if row is None:
                return {"state": "empty"}
            can_ask = (
                row.last_request_at is None
                or cooldown <= 0
                or (self._now() - row.last_request_at).total_seconds() >= cooldown
            )
            open_task = (
                session.query(CooperationTask)
                .filter(
                    CooperationTask.helper_id == row.id,
                    CooperationTask.status.in_(OPEN_TASK_STATUSES),
                )
                .order_by(CooperationTask.id.desc())
                .first()
            )
            open_id = int(open_task.id) if open_task is not None else None
            open_group_id = int(open_task.group_id) if open_task is not None else None
            if open_id is not None and not next_task:
                return {"state": "open", "task": self.task(open_id), "helper": helper}
            if not can_ask:
                if open_id is not None:
                    return {"state": "open", "task": self.task(open_id), "helper": helper}
                return {"state": "cooldown", "seconds": cooldown}
            if open_id is not None and next_task:
                session.query(CooperationTask).filter(
                    CooperationTask.id == open_id
                ).update(
                    {
                        "status": "cancelled",
                        "finished_at": self._now(),
                        "last_error": "همکار درخواست وظیفهٔ بعدی کرد",
                    },
                    synchronize_session=False,
                )
                group = session.get(CooperationGroup, open_group_id)
                if group is not None and group.status != "completed":
                    group.status = "waiting"
                    group.assigned_helper_id = None
            row.last_request_at = self._now()
            row.last_active_at = self._now()
            session.commit()
        if open_id is not None and next_task:
            self._audit(actor, "coop_task_skipped", "task", open_id, {})
        allowed, reason = self._helper_has_room(int(helper["id"]))
        if not allowed:
            return {"state": reason, "helper": helper}
        # The group the volunteer just handed back is not offered to them again
        # immediately: it goes to someone else, which is the whole point.
        outcome = self._assign(
            helper["id"], actor=actor,
            exclude_group_id=open_group_id if next_task else None,
        )
        if outcome is None:
            return {"state": "empty", "helper": helper}
        if outcome.get("state") == "no_bots":
            return {"state": "no_bots", "helper": helper}
        return {**outcome, "helper": helper}

    def _helper_has_room(self, helper_id: int) -> tuple[bool, str]:
        """Fairness caps: no hoarding, no queue of ten missions for one person."""
        max_open = int(self.setting("max_open_tasks_per_helper") or 0)
        max_daily = int(self.setting("max_daily_tasks") or 0)
        day_start = self._now() - timedelta(hours=24)
        with self.db.session() as session:
            open_tasks = (
                session.query(CooperationTask)
                .filter(
                    CooperationTask.helper_id == int(helper_id),
                    CooperationTask.status.in_(OPEN_TASK_STATUSES),
                )
                .count()
            )
            completed_today = (
                session.query(CooperationTask)
                .filter(
                    CooperationTask.helper_id == int(helper_id),
                    CooperationTask.status == "completed",
                    CooperationTask.finished_at >= day_start,
                )
                .count()
            )
            helper = session.get(CooperationHelper, int(helper_id))
            status = helper.status if helper is not None else "active"
        slot = distribution.HelperSlot(
            helper_id=int(helper_id),
            open_tasks=int(open_tasks),
            completed_today=int(completed_today),
            completed_total=int(helper.completed_tasks or 0) if helper else 0,
            status=str(status or "active"),
        )
        return distribution.helper_allowed(slot, max_open=max_open, max_daily=max_daily)

    def release_expired(self) -> int:
        """Expire overdue tasks and put their groups back in the queue."""
        now = self._now()
        released = 0
        expired: list[tuple[int, int, str]] = []
        with self.db.session() as session:
            rows = (
                session.query(CooperationTask)
                .filter(
                    CooperationTask.status.in_(OPEN_TASK_STATUSES),
                    (CooperationTask.expires_at.isnot(None))
                    | (CooperationTask.deadline_at.isnot(None)),
                )
                .all()
            )
            for task in rows:
                # The earlier of the two fields wins, so a mission edited by an
                # older reader (``deadline_at`` only) still expires on time.
                limits = [
                    value for value in (task.expires_at, task.deadline_at)
                    if value is not None
                ]
                if not limits or min(limits) >= now:
                    continue
                task.status = "expired"
                task.finished_at = now
                task.released_at = now
                task.release_reason = "expired"
                task.last_error = "مهلت انجام تمام شد"
                group = session.get(CooperationGroup, task.group_id)
                if group is not None and group.deleted_at is None and group.enabled:
                    if self._all_bots_verified(session, group.id):
                        group.status = "completed"
                        group.completed_at = group.completed_at or now
                    else:
                        group.status = "waiting"
                    group.assigned_helper_id = None
                    group.assigned_at = None
                expired.append(
                    (
                        int(task.id),
                        int(task.helper_id),
                        (group.title or group.external_id) if group is not None else "",
                    )
                )
                released += 1
            session.commit()
        if released:
            self._audit("system", "coop_tasks_expired", "task", 0, {"count": released})
        # The volunteer is not in the chat right now (this runs from the loop),
        # so the notice is queued; the dedupe key makes a re-run harmless.
        if self.notifier is not None:
            for task_id, helper_id, title in expired:
                self.notifier.queue_helper(
                    helper_id, kind="task_expired",
                    dedupe_key=f"expired:{task_id}", task_id=task_id,
                    text=(
                        f"⏳ مهلت مأموریت «{title or 'گروه'}» (#{task_id}) تمام شد "
                        "و گروه به صف برگشت.\nهر وقت خواستی از «شروع همکاری» "
                        "وظیفهٔ تازه بگیر."
                    ),
                )
        return released

    # ----------------------------------------------------------- verification
    def submit_done(self, telegram_user_id: Any, task_id: int, *,
                    verifier=None, source: str = "helper") -> dict[str, Any]:
        """Volunteer pressed «انجام شد»: verify, never trust the button."""
        if verifier is None:
            verifier = self.verifier
        user_id = str(telegram_user_id or "").strip()
        with self.db.session() as session:
            task = session.get(CooperationTask, int(task_id))
            if task is None:
                raise CooperationError("وظیفه پیدا نشد")
            helper = session.get(CooperationHelper, int(task.helper_id))
            if helper is None or helper.telegram_user_id != user_id:
                raise CooperationError("این وظیفه مال شما نیست")
            if task.status not in OPEN_TASK_STATUSES:
                return {
                    "state": "closed",
                    "status": task.status,
                    "task": self.task(int(task.id)),
                }
            group = session.get(CooperationGroup, int(task.group_id))
            if group is None:
                raise CooperationError("گروه پیدا نشد")
            external_id = group.external_id
            title = group.title or group.external_id
            bot_ids = json.loads(task.bot_ids_json or "[]")
            bots = [
                {
                    "id": int(bot.id),
                    "account_id": bot.account_id,
                    "username": bot.username,
                    "bot_user_id": bot.bot_user_id,
                }
                for bot in session.query(CooperationBot)
                .filter(CooperationBot.id.in_([int(value) for value in bot_ids]))
                .all()
            ]
            group_id = int(group.id)
            helper_id = int(helper.id)
            task = None  # do not hold a transaction across the network call

        # ADR-003: the network check happens with no transaction open.
        results: dict[int, dict[str, Any]] = {}
        checked = False
        if verifier is not None and bots:
            try:
                results = verifier.verify_group(external_id, bots) or {}
                checked = True
            except Exception as exc:  # noqa: BLE001 - reported, never raised
                log.warning("cooperation verification failed: %s", type(exc).__name__)
                results = {}
        now = self._now()
        with self.db.session() as session:
            task = session.get(CooperationTask, int(task_id))
            if task is None:
                raise CooperationError("وظیفه پیدا نشد")
            if task.status not in OPEN_TASK_STATUSES:
                return {"state": "closed", "status": task.status,
                        "task": self.task(int(task.id))}
            verified_ids: list[int] = []
            pending: list[dict[str, Any]] = []
            for bot in bots:
                outcome = results.get(int(bot["id"])) or {}
                status = str(outcome.get("status") or "")
                if status not in BOT_STATUSES:
                    status = "unknown" if checked else "missing"
                cell_status = {
                    "verified": "verified",
                    "missing": "missing",
                    "denied": "needs_review",
                }.get(status, "unknown")
                cell = upsert_presence(
                    session,
                    group_id=int(group_id),
                    bot_id=int(bot["id"]),
                    status=cell_status,
                    source=source,
                    error_code=str(outcome.get("error_code") or ""),
                    error_text=str(outcome.get("error") or ""),
                    now=now,
                )
                session.add(
                    MembershipCheck(
                        group_id=int(group_id),
                        bot_id=int(bot["id"]),
                        external_id=str(external_id)[:256],
                        status=cell_status,
                        source=source,
                        error_code=str(outcome.get("error_code") or "")[:64],
                        error_text=str(outcome.get("error") or "")[:300],
                        attempt=int(cell.attempt_count or 1),
                        created_at=now,
                    )
                )
                if status == "verified":
                    verified_ids.append(int(bot["id"]))
                else:
                    pending.append(
                        {
                            "username": bot["username"],
                            "status": status,
                            "error": str(outcome.get("error") or ""),
                        }
                    )
            task.attempts = int(task.attempts or 0) + 1
            all_verified = bool(bots) and len(verified_ids) == len(bots)
            group = session.get(CooperationGroup, group_id)
            helper = session.get(CooperationHelper, helper_id)
            next_task: dict[str, Any] | None = None
            if all_verified:
                task.status = "completed"
                task.finished_at = now
                task.last_error = None
                task.result_json = json.dumps(
                    {"verified": verified_ids, "checked": checked}, ensure_ascii=False
                )
                if helper is not None:
                    helper.completed_tasks = int(helper.completed_tasks or 0) + 1
                if group is not None:
                    if self._all_bots_verified(session, group_id):
                        group.status = "completed"
                        group.completed_at = now
                        # Keep the helper who finished it: the owner panel must
                        # answer "which volunteer completed this group?".
                    else:
                        group.status = "waiting"
                        group.assigned_helper_id = None
                        group.assigned_at = None
            else:
                if checked and pending:
                    task.status = "assigned"
                    task.last_error = "; ".join(
                        f"{item['username']}: {item['error'] or item['status']}"
                        for item in pending
                    )[:500]
                else:
                    # No conclusive answer: a human decides, nothing is rewarded.
                    task.status = "needs_review"
                    task.last_error = "بررسی خودکار ممکن نشد؛ منتظر تأیید مدیر"
                if group is not None:
                    group.status = "needs_review" if not checked else "in_progress"
                    group.last_error = task.last_error
            session.commit()
        outcome: dict[str, Any] = {
            "state": "verified" if all_verified else "pending",
            "task": self.task(int(task_id)),
            "verified_ids": verified_ids,
            "pending": pending,
            "checked": checked,
            "group_completed": bool(all_verified) and self.group_completed(group_id),
        }
        self._audit(
            source, "coop_task_submitted", "task", task_id,
            {
                "verified": all_verified,
                "checked": checked,
                "bots": verified_ids,
                "pending": [item["username"] for item in pending],
            },
        )
        if all_verified and outcome["group_completed"]:
            self._audit(source, "coop_group_completed", "group", group_id,
                        {"title": title})
        if all_verified:
            follow = self._assign(helper_id, actor=source)
            if follow and follow.get("state") == "task":
                next_task = follow["task"]
        outcome["next_task"] = next_task
        return outcome

    def owner_approve(self, task_id: int, *, actor: str = "manager") -> dict[str, Any]:
        """Manual confirmation when the API could not answer (owner decides)."""
        with self.db.session() as session:
            task = session.get(CooperationTask, int(task_id))
            if task is None:
                raise CooperationError("وظیفه پیدا نشد")
            group = session.get(CooperationGroup, int(task.group_id))
            if group is None:
                raise CooperationError("گروه پیدا نشد")
            now = self._now()
            bot_ids = [int(value) for value in json.loads(task.bot_ids_json or "[]")]
            for bot_id in bot_ids:
                # An owner approval is an explicit action, recorded as such: the
                # matrix shows where the verdict came from.
                upsert_presence(
                    session,
                    group_id=int(group.id),
                    bot_id=int(bot_id),
                    status="verified",
                    source=actor,
                    error_text="تأیید دستی مدیر",
                    now=now,
                )
                session.add(
                    MembershipCheck(
                        group_id=int(group.id),
                        bot_id=int(bot_id),
                        external_id=str(group.external_id or "")[:256],
                        status="verified",
                        source=actor,
                        error_text="تأیید دستی مدیر",
                        created_at=now,
                    )
                )
            task.status = "completed"
            task.finished_at = now
            task.last_error = None
            helper = session.get(CooperationHelper, int(task.helper_id))
            if helper is not None:
                helper.completed_tasks = int(helper.completed_tasks or 0) + 1
            if self._all_bots_verified(session, group.id):
                group.status = "completed"
                group.completed_at = now
                group.assigned_helper_id = task.helper_id
            else:
                group.status = "waiting"
                group.assigned_helper_id = None
            group_id = int(group.id)
            helper_id = int(task.helper_id)
            title = group.title or group.external_id
            session.commit()
        self._audit(actor, "coop_task_approved", "task", task_id, {})
        # The owner's decision happened outside the volunteer's chat, so it is
        # the one completion the volunteer cannot see: queue it.
        if self.notifier is not None:
            self.notifier.queue_helper(
                helper_id, kind="task_done",
                dedupe_key=f"done:{int(task_id)}", task_id=int(task_id),
                group_id=group_id,
                text=(
                    f"✅ مأموریت «{title}» تأیید شد.\n"
                    "مدیر عضویت ربات‌ها را تأیید کرد. ممنون!"
                ),
            )
        return {"state": "verified", "group_completed": self.group_completed(group_id)}

    def owner_release_task(self, task_id: int, *, note: str = "",
                           actor: str = "manager") -> dict[str, Any]:
        """The owner frees a mission: the group goes back to the queue.

        Nothing is deleted: the task keeps its row with ``release_reason`` set,
        so the volunteer's history and the assignment log stay readable.
        """
        now = self._now()
        with self.db.session() as session:
            task = session.get(CooperationTask, int(task_id))
            if task is None:
                raise CooperationError("وظیفه پیدا نشد")
            if task.status not in OPEN_TASK_STATUSES:
                return {"state": "closed", "status": task.status}
            task.status = "cancelled"
            task.finished_at = now
            task.released_at = now
            task.release_reason = "owner"
            task.last_error = (note or "مدیر مأموریت را آزاد کرد")[:500]
            group = session.get(CooperationGroup, int(task.group_id))
            group_id = int(task.group_id)
            if group is not None:
                if group.status != "completed":
                    group.status = (
                        "waiting"
                        if group.deleted_at is None and group.enabled
                        else "disabled"
                    )
                group.assigned_helper_id = None
                group.assigned_at = None
            session.commit()
        self._audit(actor, "coop_task_released", "task", int(task_id),
                    {"group_id": group_id, "note": note[:200]})
        return {"state": "released", "group_id": group_id}

    def owner_reassign(self, task_id: int, helper_id: int,
                       *, actor: str = "manager") -> dict[str, Any]:
        """Hand the same group to another volunteer, through a real task row.

        The old mission is closed with ``release_reason='reassigned'``; the new
        one is created with the same rule as a normal assignment (fairness caps,
        expiry, one open task per group enforced by the database).
        """
        allowed, _reason = self._helper_has_room(int(helper_id))
        if not allowed:
            raise CooperationError(
                "این همکار در حال حاضر ظرفیت ندارد (سقف مأموریت باز یا سقف روزانه)"
            )
        now = self._now()
        with self.db.session() as session:
            task = session.get(CooperationTask, int(task_id))
            if task is None:
                raise CooperationError("وظیفه پیدا نشد")
            if task.status not in OPEN_TASK_STATUSES:
                return {"state": "closed", "status": task.status}
            helper = session.get(CooperationHelper, int(helper_id))
            if helper is None:
                raise CooperationError("همکار پیدا نشد")
            if helper.status != "active":
                raise CooperationError("این همکار فعال نیست")
            group = session.get(CooperationGroup, int(task.group_id))
            if group is None or group.deleted_at is not None:
                raise CooperationError("گروه این مأموریت در دسترس نیست")
            bots = self._missing_bots(session, int(group.id))
            if not bots:
                raise CooperationError("همهٔ ربات‌ها در این گروه تأیید شده‌اند؛ مأموریتی لازم نیست")
            task.status = "cancelled"
            task.finished_at = now
            task.released_at = now
            task.release_reason = "reassigned"
            task.last_error = "مدیر مأموریت را به همکار دیگری داد"
            session.flush()
            per_task = int(self.setting("bots_per_task") or 1)
            timeout = int(self.setting("task_timeout_minutes") or 60)
            expires_at = now + timedelta(minutes=timeout)
            fresh = CooperationTask(
                group_id=int(group.id),
                helper_id=int(helper_id),
                bot_ids_json=json.dumps([bot["id"] for bot in bots[:per_task]]),
                status="assigned",
                assigned_at=now,
                deadline_at=expires_at,
                expires_at=expires_at,
            )
            session.add(fresh)
            try:
                session.flush()
            except IntegrityError as exc:
                session.rollback()
                raise CooperationError("یک مأموریت باز دیگر برای این گروه هست") from exc
            group.status = "assigned"
            group.assigned_helper_id = int(helper_id)
            group.assigned_at = now
            group.last_error = None
            new_id = int(fresh.id)
            group_id = int(group.id)
            session.commit()
        self._audit(actor, "coop_task_reassigned", "task", new_id,
                    {"group_id": group_id, "previous_task": int(task_id),
                     "helper_id": int(helper_id)})
        return {"state": "reassigned", "task_id": new_id,
                "group_id": group_id}

    def owner_reject(self, task_id: int, *, note: str = "",
                     actor: str = "manager") -> dict[str, Any]:
        with self.db.session() as session:
            task = session.get(CooperationTask, int(task_id))
            if task is None:
                raise CooperationError("وظیفه پیدا نشد")
            group = session.get(CooperationGroup, int(task.group_id))
            now = self._now()
            task.status = "failed"
            task.finished_at = now
            task.last_error = (note or "مدیر وظیفه را رد کرد")[:500]
            helper = session.get(CooperationHelper, int(task.helper_id))
            if helper is not None:
                helper.rejected_tasks = int(helper.rejected_tasks or 0) + 1
            if group is not None and group.status != "completed":
                group.status = "waiting"
                group.assigned_helper_id = None
                group.assigned_at = None
                group.last_error = task.last_error
            session.commit()
        self._audit(actor, "coop_task_rejected", "task", task_id, {"note": note})
        return {"state": "failed"}

    # --------------------------------------------------------------- read models
    def _group_row(self, group: CooperationGroup, session) -> dict[str, Any]:
        presence = self._presence(session, [int(group.id)])
        bots = self._active_bots(session)
        missing = [bot for bot in bots if presence.get((int(group.id), bot["id"])) != "verified"]
        helper_name = ""
        if group.assigned_helper_id:
            helper = session.get(CooperationHelper, int(group.assigned_helper_id))
            if helper is not None:
                helper_name = helper.full_name or (
                    f"@{helper.username}" if helper.username else helper.telegram_user_id
                )
        return {
            "id": int(group.id),
            "title": group.title or group.external_id,
            "external_id": group.external_id,
            "invite_link": group.invite_link or "",
            "enabled": bool(group.enabled),
            "status": group.status,
            "status_fa": STATUS_LABELS_FA.get(group.status, group.status),
            "assigned_helper": helper_name,
            "assigned_helper_id": group.assigned_helper_id,
            "assigned_at": group.assigned_at,
            "completed_at": group.completed_at,
            "created_at": group.created_at,
            "missing_bots": [
                {"id": bot["id"], "username": bot["username"]} for bot in missing
            ],
            "bots_total": len(bots),
            "bots_done": len(bots) - len(missing),
            "last_error": group.last_error or "",
            # Phase 2: why a group can or cannot be handed out.
            "id_kind": group.id_kind or "unknown",
            "assignable": bool(missing) and (group.id_kind or "") in (
                "username", "chat_id"
            ),
            "blocked": bool(missing),
            "priority": int(group.priority or 0),
            "difficulty": int(group.difficulty or 1),
            "last_checked_at": group.last_checked_at,
        }

    def list_groups(self, *, status: str | None = None, search: str = "",
                    limit: int = 500) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(CooperationGroup).filter(
                CooperationGroup.deleted_at.is_(None)
            )
            if status:
                query = query.filter(CooperationGroup.status == status)
            if search.strip():
                needle = f"%{search.strip()}%"
                query = query.filter(
                    (CooperationGroup.title.ilike(needle))
                    | (CooperationGroup.external_id.ilike(needle))
                )
            rows = query.order_by(CooperationGroup.id.desc()).limit(int(limit)).all()
            return [self._group_row(row, session) for row in rows]

    def group_completed(self, group_id: int) -> bool:
        with self.db.session() as session:
            group = session.get(CooperationGroup, int(group_id))
            return bool(group is not None and group.status == "completed")

    def task(self, task_id: int) -> dict[str, Any]:
        with self.db.session() as session:
            task = session.get(CooperationTask, int(task_id))
            if task is None:
                raise CooperationError("وظیفه پیدا نشد")
            return self._task_row(task, session)

    def _task_row(self, task: CooperationTask, session) -> dict[str, Any]:
        group = session.get(CooperationGroup, int(task.group_id))
        helper = session.get(CooperationHelper, int(task.helper_id))
        bot_ids = [int(value) for value in json.loads(task.bot_ids_json or "[]")]
        bots = [
            {
                "id": int(bot.id),
                "username": bot.username,
                "bot_user_id": bot.bot_user_id,
            }
            for bot in session.query(CooperationBot)
            .filter(CooperationBot.id.in_(bot_ids))
            .all()
        ]
        presence = self._presence(session, [int(task.group_id)])
        for bot in bots:
            bot["presence"] = presence.get((int(task.group_id), bot["id"]), "missing")
        return {
            "id": int(task.id),
            "group_id": int(task.group_id),
            "title": (group.title or group.external_id) if group else "",
            "external_id": group.external_id if group else "",
            "invite_link": (group.invite_link or "") if group else "",
            "helper_id": int(task.helper_id),
            "helper": (
                (helper.full_name or helper.username or helper.telegram_user_id)
                if helper else ""
            ),
            "telegram_user_id": helper.telegram_user_id if helper else "",
            "bots": bots,
            "status": task.status,
            "status_fa": STATUS_LABELS_FA.get(task.status, task.status),
            "assigned_at": task.assigned_at,
            "deadline_at": task.deadline_at,
            "finished_at": task.finished_at,
            "attempts": int(task.attempts or 0),
            "last_error": task.last_error or "",
        }

    def task_rows(self, *, helper_id: int | None = None, status: str | None = None,
                  limit: int = 200) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(CooperationTask)
            if helper_id is not None:
                query = query.filter(CooperationTask.helper_id == int(helper_id))
            if status:
                query = query.filter(CooperationTask.status == status)
            rows = query.order_by(CooperationTask.id.desc()).limit(int(limit)).all()
            return [self._task_row(row, session) for row in rows]

    def helper_history(self, telegram_user_id: Any, limit: int = 20) -> list[dict[str, Any]]:
        with self.db.session() as session:
            helper = (
                session.query(CooperationHelper)
                .filter(
                    CooperationHelper.telegram_user_id
                    == str(telegram_user_id or "").strip()
                )
                .first()
            )
            if helper is None:
                return []
            return self.task_rows(
                helper_id=int(helper.id), status="completed", limit=limit
            )

    @staticmethod
    def _helper_row(helper: CooperationHelper) -> dict[str, Any]:
        return {
            "id": int(helper.id),
            "telegram_user_id": helper.telegram_user_id,
            "username": helper.username or "",
            "full_name": helper.full_name or "",
            "status": helper.status,
            "completed_tasks": int(helper.completed_tasks or 0),
            "rejected_tasks": int(helper.rejected_tasks or 0),
            "created_at": helper.created_at,
            "last_active_at": helper.last_active_at,
        }

    def helper_rows(self) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = session.query(CooperationHelper).order_by(
                CooperationHelper.id.desc()
            ).all()
            return [self._helper_row(row) for row in rows]

    def events(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = (
                session.query(CooperationEvent)
                .order_by(CooperationEvent.id.desc())
                .limit(int(limit))
                .all()
            )
            result = []
            for row in rows:
                try:
                    detail = json.loads(row.detail_json or "{}")
                except json.JSONDecodeError:
                    detail = {}
                result.append(
                    {
                        "id": int(row.id),
                        "entity_type": row.entity_type,
                        "entity_id": row.entity_id,
                        "actor": row.actor,
                        "action": row.action,
                        "detail": detail,
                        "created_at": row.created_at,
                    }
                )
            return result

    # ---------------------------------------------------------- phase 2: matrix
    def scan_group(self, group_id: int, *, source: str = "owner") -> dict[str, Any]:
        """One real membership pass for one group (Bot API, per-bot token)."""
        return self.matrix.scan_group(int(group_id), source=source)

    def scan_due(self, *, limit: int = 20, source: str = "scheduler") -> dict[str, Any]:
        return self.matrix.scan_due(limit=int(limit), source=source)

    def matrix_rows(self, *, limit: int = 200, only: str = "all") -> list[dict[str, Any]]:
        return self.matrix.matrix(limit=int(limit), only=only)

    def needs_fix(self, *, limit: int = 500) -> list[dict[str, Any]]:
        """Groups no mission can be handed out for until the owner fixes them."""
        return self.matrix.needs_fix(limit=int(limit))

    def membership_counts(self) -> dict[str, Any]:
        return self.matrix.counts()

    def set_group_priority(self, group_id: int, priority: int,
                           *, actor: str = "manager") -> dict[str, Any]:
        with self.db.session() as session:
            group = session.get(CooperationGroup, int(group_id))
            if group is None or group.deleted_at is not None:
                raise CooperationError("گروه پیدا نشد")
            group.priority = max(0, min(100, int(priority)))
            session.commit()
            row = self._group_row(group, session)
        self._audit(actor, "coop_group_priority", "group", group_id,
                    {"priority": row["priority"]})
        return row

    # ------------------------------------------------------- phase 3: reports
    def report_issue(self, telegram_user_id: Any, task_id: int, reason: str, *,
                     note: str = "", actor: str = "helper") -> dict[str, Any]:
        """A volunteer's claim about one group. A claim is not a verdict.

        The mission is closed with ``release_reason='reported'`` so the same
        volunteer can take the next group at once. The group goes to
        ``needs_review`` and stays out of the queue until the owner decides; no
        group is ever disabled by a volunteer's report. The owner's list is the
        ``coop_reports`` row, and the notice is queued for the loop, not sent
        from this call.
        """
        reason = str(reason or "").strip()
        if reason not in REPORT_REASON_LABELS_FA:
            raise CooperationError("دلیل گزارش نامعتبر است")
        user_id = str(telegram_user_id or "").strip()
        now = self._now()
        with self.db.session() as session:
            task = session.get(CooperationTask, int(task_id))
            if task is None:
                raise CooperationError("وظیفه پیدا نشد")
            helper = session.get(CooperationHelper, int(task.helper_id))
            if helper is None or helper.telegram_user_id != user_id:
                raise CooperationError("این وظیفه مال شما نیست")
            existing = (
                session.query(CooperationReport)
                .filter(
                    CooperationReport.task_id == int(task.id),
                    CooperationReport.reason == reason,
                )
                .first()
            )
            if existing is not None:
                return {
                    "state": "duplicate", "report_id": int(existing.id),
                    "reason": reason,
                    "label": REPORT_REASON_LABELS_FA[reason],
                }
            if task.status not in OPEN_TASK_STATUSES:
                return {
                    "state": "closed", "status": task.status,
                    "task": self.task(int(task.id)),
                }
            group = session.get(CooperationGroup, int(task.group_id))
            group_id = int(task.group_id)
            report = CooperationReport(
                task_id=int(task.id),
                group_id=group_id,
                helper_id=int(helper.id),
                telegram_user_id=user_id,
                reason=reason,
                note=str(note or "")[:300],
                status="open",
                created_at=now,
            )
            session.add(report)
            session.flush()
            report_id = int(report.id)
            label = REPORT_REASON_LABELS_FA[reason]
            task.status = "cancelled"
            task.finished_at = now
            task.released_at = now
            task.release_reason = "reported"
            task.last_error = label[:500]
            title = ""
            if group is not None:
                title = group.title or group.external_id
                group.status = "needs_review"
                group.assigned_helper_id = None
                group.assigned_at = None
                group.last_error = label
            session.commit()
        self._audit(
            actor, "coop_report_opened", "group", group_id,
            {"report_id": report_id, "reason": reason,
             "task_id": int(task_id), "group": title},
        )
        return {
            "state": "reported", "report_id": report_id, "reason": reason,
            "label": label, "title": title, "group_id": group_id,
        }

    def finish_flow(self, telegram_user_id: Any, *, actor: str = "helper") -> dict[str, Any]:
        """Compat: «تمام شد» closes the helper's open tasks and returns the count."""
        helper = self.register_helper(telegram_user_id)
        done = 0
        released = 0
        with self.db.session() as session:
            row = session.get(CooperationHelper, int(helper["id"]))
            if row is not None:
                done = int(row.completed_tasks or 0)
            open_tasks = (
                session.query(CooperationTask)
                .filter(
                    CooperationTask.helper_id == int(helper["id"]),
                    CooperationTask.status.in_(OPEN_TASK_STATUSES),
                )
                .all()
            )
            now = self._now()
            for task in open_tasks:
                task.status = "cancelled"
                task.finished_at = now
                task.released_at = now
                task.release_reason = "finished"
                group = session.get(CooperationGroup, int(task.group_id))
                if group is not None and group.status != "completed":
                    group.status = "waiting"
                    group.assigned_helper_id = None
                    group.assigned_at = None
                released += 1
            session.commit()
        if released:
            self._audit(actor, "coop_flow_finished", "helper", int(helper["id"]),
                        {"released": released})
        return {"done": done, "released": released}

    def reject_group(self, telegram_user_id: Any, task_id: int, *, note: str = "",
                     actor: str = "helper") -> dict[str, Any]:
        """Compat: «این گروه ربات را قبول نمی‌کند» disables the group for everyone
        and hands the same volunteer the next mission."""
        helper = self.register_helper(telegram_user_id)
        title = ""
        with self.db.session() as session:
            task = session.get(CooperationTask, int(task_id))
            if task is None:
                raise CooperationError
            group = session.get(CooperationGroup, int(task.group_id))
            now = self._now()
            task.status = "cancelled"
            task.finished_at = now
            task.released_at = now
            task.release_reason = "rejected"
            task.last_error = str(note or "گروه ربات را نمی‌پذیرد")[:500]
            if group is not None:
                title = group.title or group.external_id or ""
                group.enabled = False
                group.status = "disabled"
                group.assigned_helper_id = None
                group.assigned_at = None
                group.last_error = str(note or "گروه ربات را نمی‌پذیرد")[:500]
            session.commit()
        self._audit(actor, "coop_group_rejected", "task", int(task_id), {"title": title})
        outcome = self.request_task(telegram_user_id, next_task=True, actor=actor)
        return {**outcome, "rejected": title}

    def skip_task(self, telegram_user_id: Any, task_id: int, *, note: str = "",
                  actor: str = "helper") -> dict[str, Any]:
        """«رد کردن مأموریت»: the group goes to someone else, not to the bin."""
        user_id = str(telegram_user_id or "").strip()
        now = self._now()
        with self.db.session() as session:
            task = session.get(CooperationTask, int(task_id))
            if task is None:
                raise CooperationError("وظیفه پیدا نشد")
            helper = session.get(CooperationHelper, int(task.helper_id))
            if helper is None or helper.telegram_user_id != user_id:
                raise CooperationError("این وظیفه مال شما نیست")
            if task.status not in OPEN_TASK_STATUSES:
                return {"state": "closed", "status": task.status}
            task.status = "cancelled"
            task.finished_at = now
            task.released_at = now
            task.release_reason = "skipped"
            task.last_error = (note or "همکار مأموریت را رد کرد")[:500]
            group = session.get(CooperationGroup, int(task.group_id))
            if group is not None:
                if group.status != "completed":
                    if group.deleted_at is None and group.enabled:
                        group.status = "waiting"
                    group.last_error = ""
                group.assigned_helper_id = None
                group.assigned_at = None
            group_id = int(task.group_id)
            session.commit()
        self._audit(actor, "coop_task_skipped", "task", int(task_id),
                    {"group_id": group_id})
        return {"state": "skipped", "group_id": group_id, "title": ""}

    def decide_report(self, report_id: int, decision: str, *, note: str = "",
                      actor: str = "manager") -> dict[str, Any]:
        """The owner's answer to one report. Accepting never disables a group."""
        decision = str(decision or "").strip()
        if decision not in {"accepted", "dismissed"}:
            raise CooperationError("تصمیم گزارش نامعتبر است")
        now = self._now()
        with self.db.session() as session:
            report = session.get(CooperationReport, int(report_id))
            if report is None:
                raise CooperationError("گزارش پیدا نشد")
            if report.status != "open":
                return {"state": "closed", "status": report.status}
            report.status = decision
            report.decision = decision
            report.resolved_at = now
            report.resolved_by = str(actor or "")[:64]
            group_id = int(report.group_id or 0)
            helper_id = int(report.helper_id or 0)
            task_id = int(report.task_id or 0)
            group = session.get(CooperationGroup, group_id) if group_id else None
            title = ""
            group_status = ""
            if group is not None:
                title = group.title or group.external_id
                if decision == "accepted":
                    # The owner still decides the group; the claim only flags it.
                    group.status = "needs_review"
                    group.last_error = (
                        "گزارش پذیرفته‌شده: "
                        + REPORT_REASON_LABELS_FA.get(report.reason, report.reason)
                    )
                else:
                    others = (
                        session.query(CooperationReport)
                        .filter(
                            CooperationReport.group_id == int(group.id),
                            CooperationReport.id != int(report.id),
                            CooperationReport.status == "open",
                        )
                        .count()
                    )
                    if (
                        not others
                        and group.deleted_at is None
                        and group.enabled
                        and group.status == "needs_review"
                    ):
                        group.status = (
                            "completed"
                            if self._all_bots_verified(session, int(group.id))
                            else "waiting"
                        )
                    if not others:
                        group.last_error = ""
                group_status = group.status
            session.commit()
        self._audit(
            actor, "coop_report_decided", "group", group_id,
            {"report_id": int(report_id), "decision": decision, "note": note[:200]},
        )
        if helper_id and self.notifier is not None:
            if decision == "accepted":
                text = (
                    f"✅ گزارش شما برای «{title or 'گروه'}» بررسی شد و پذیرفته شد.\n"
                    "ممنون که اطلاع دادی؛ گروه برای بررسی در فهرست مدیر ماند."
                )
            else:
                text = (
                    f"↩️ گزارش شما برای «{title or 'گروه'}» پذیرفته نشد.\n"
                    "گروه دوباره در صف وظایف است؛ اگر مشکل هنوز هست با مدیریت تماس بگیر."
                )
            self.notifier.queue_helper(
                helper_id, kind="report_decided",
                dedupe_key=f"report:{int(report_id)}:{decision}",
                text=text, group_id=group_id or None, task_id=task_id or None,
            )
        return {"state": "decided", "decision": decision,
                "group_status": group_status, "title": title}

    def report_rows(self, *, status: str = "open", limit: int = 100) -> list[dict[str, Any]]:
        """The owner's review queue, newest first."""
        with self.db.session() as session:
            query = session.query(CooperationReport)
            if status:
                query = query.filter(CooperationReport.status == status)
            rows = query.order_by(CooperationReport.id.desc()).limit(int(limit)).all()
            result = []
            for row in rows:
                group = (
                    session.get(CooperationGroup, int(row.group_id))
                    if row.group_id else None
                )
                helper = (
                    session.get(CooperationHelper, int(row.helper_id))
                    if row.helper_id else None
                )
                result.append(
                    {
                        "id": int(row.id),
                        "group_id": int(row.group_id or 0),
                        "task_id": int(row.task_id or 0),
                        "title": (group.title or group.external_id) if group else "",
                        "reason": row.reason,
                        "reason_fa": REPORT_REASON_LABELS_FA.get(row.reason, row.reason),
                        "note": row.note or "",
                        "status": row.status,
                        "decision": row.decision or "",
                        "helper": (
                            (helper.full_name or helper.username or helper.telegram_user_id)
                            if helper else ""
                        ),
                        "telegram_user_id": row.telegram_user_id or "",
                        "created_at": row.created_at,
                        "resolved_at": row.resolved_at,
                    }
                )
            return result

    def open_reports(self) -> int:
        with self.db.session() as session:
            return int(
                session.query(CooperationReport)
                .filter(CooperationReport.status == "open")
                .count()
            )

    # ------------------------------------------------- phase 3: helper profile
    def helper_status(self, telegram_user_id: Any) -> dict[str, Any]:
        """The volunteer's own numbers, counted from stored rows only."""
        user_id = str(telegram_user_id or "").strip()
        with self.db.session() as session:
            helper = (
                session.query(CooperationHelper)
                .filter(CooperationHelper.telegram_user_id == user_id)
                .first()
            )
            if helper is None:
                return {"registered": False}
            completed = int(helper.completed_tasks or 0)
            rejected = int(helper.rejected_tasks or 0)
            open_tasks = (
                session.query(CooperationTask)
                .filter(
                    CooperationTask.helper_id == int(helper.id),
                    CooperationTask.status.in_(OPEN_TASK_STATUSES),
                )
                .count()
            )
            reports = (
                session.query(CooperationReport)
                .filter(CooperationReport.helper_id == int(helper.id))
                .count()
            )
            helpers = session.query(CooperationHelper).count()
            ahead = (
                session.query(CooperationHelper)
                .filter(CooperationHelper.completed_tasks > completed)
                .count()
            )
            points = max(0, completed * 10 - rejected * 5)
            return {
                "registered": True,
                "helper_id": int(helper.id),
                "telegram_user_id": helper.telegram_user_id,
                "username": helper.username or "",
                "full_name": helper.full_name or "",
                "status": helper.status,
                "blocked": helper.status == "blocked",
                "completed": completed,
                "rejected": rejected,
                "open_tasks": int(open_tasks),
                "reports": int(reports),
                "points": int(points),
                "level": 1 + min(5, int(points) // 20),
                "rank": int(ahead) + 1,
                "helpers": int(helpers),
            }

    def leaderboard(self, limit: int = 10) -> list[dict[str, Any]]:
        """Rank from verified missions only. No full id is shown to anyone."""
        with self.db.session() as session:
            rows = (
                session.query(CooperationHelper)
                .order_by(
                    CooperationHelper.completed_tasks.desc(),
                    CooperationHelper.id.asc(),
                )
                .limit(max(1, int(limit)))
                .all()
            )
            result = []
            for row in rows:
                completed = int(row.completed_tasks or 0)
                if completed <= 0:
                    continue
                rejected = int(row.rejected_tasks or 0)
                name = (row.full_name or "").strip()
                if not name and row.username:
                    name = f"@{row.username}"
                if not name:
                    name = "همکار"
                result.append(
                    {
                        "helper_id": int(row.id),
                        "telegram_user_id": row.telegram_user_id,
                        "label": name[:40],
                        "completed": completed,
                        "points": int(max(0, completed * 10 - rejected * 5)),
                    }
                )
            return result

    # ------------------------------------------------------- needs-fix repair
    def set_pending_fix(self, telegram_user_id: Any, group_id: int) -> None:
        """Remember which group the owner is about to repair."""
        uid = str(telegram_user_id or "").strip()
        if not uid:
            raise CooperationError("شناسهٔ مدیر خالی است")
        key = f"{SETTING_PREFIX}fix_pending.{uid}"
        with self.db.session() as session:
            row = session.get(Setting, key)
            payload = json.dumps({"group_id": int(group_id)})
            if row is None:
                session.add(Setting(key=key, value_json=payload))
            else:
                row.value_json = payload
                row.updated_at = self._now()
            session.commit()

    def pending_fix(self, telegram_user_id: Any) -> int | None:
        uid = str(telegram_user_id or "").strip()
        if not uid:
            return None
        with self.db.session() as session:
            row = session.get(Setting, f"{SETTING_PREFIX}fix_pending.{uid}")
            if row is None:
                return None
            try:
                value = json.loads(row.value_json)
            except (TypeError, ValueError):
                return None
            try:
                return int((value or {}).get("group_id") or 0) or None
            except (TypeError, ValueError):
                return None

    def clear_pending_fix(self, telegram_user_id: Any) -> None:
        uid = str(telegram_user_id or "").strip()
        if not uid:
            return
        with self.db.session() as session:
            row = session.get(Setting, f"{SETTING_PREFIX}fix_pending.{uid}")
            if row is not None:
                session.delete(row)
                session.commit()

    def fix_identifier(self, group_id: int, value: str, *,
                       actor: str = "manager") -> dict[str, Any]:
        """Give a group that no one could check a usable ``@name`` or chat id.

        This is the only way out of the needs-fix queue: a row without a public
        reference can never be verified, so handing it to a volunteer would
        waste their time. The group is re-queued for the next scan at once.
        """
        external_id, invite_link = parse_group_identifier(value)
        with self.db.session() as session:
            group = session.get(CooperationGroup, int(group_id))
            if group is None or group.deleted_at is not None:
                raise CooperationError("گروه پیدا نشد")
            if external_id:
                group.external_id = external_id
            if invite_link:
                group.invite_link = invite_link
                # The stored value follows the same shape as the importer: an
                # invite-only group keeps the link in ``external_id`` so the
                # matrix reads it as ``invite`` (usable to join, not to check)
                # instead of leaving a stale, unusable id behind.
                if id_kind_of(group.external_id or "", "") not in (
                    "username", "chat_id"
                ):
                    group.external_id = invite_link
            kind = id_kind_of(group.external_id or "", group.invite_link or "")
            group.id_kind = kind
            group.last_error = ""
            group.next_check_at = self._now()
            session.flush()
            row = self._group_row(group, session)
            session.commit()
        assignable = kind in {"username", "chat_id"}
        self._audit(
            actor, "coop_group_fixed", "group", group_id,
            {"external_id": external_id, "has_invite": bool(invite_link),
             "id_kind": kind},
        )
        return {
            "state": "fixed" if assignable else "needs_public_id",
            "group": row,
            "id_kind": kind,
            "assignable": assignable,
        }

    # ------------------------------------------------------------------ stats
    def stats(self) -> dict[str, Any]:
        self.release_expired()
        with self.db.session() as session:
            base = session.query(CooperationGroup).filter(
                CooperationGroup.deleted_at.is_(None)
            )
            total = base.count()
            counts = dict(
                session.query(
                    CooperationGroup.status, func.count(CooperationGroup.id)
                )
                .filter(CooperationGroup.deleted_at.is_(None))
                .group_by(CooperationGroup.status)
                .all()
            )
            total_tasks = session.query(CooperationTask).count()
            tasks_today = (
                session.query(CooperationTask)
                .filter(
                    CooperationTask.status == "completed",
                    CooperationTask.finished_at >= self._now() - timedelta(days=1),
                )
                .count()
            )
            helpers = session.query(CooperationHelper).count()
            active_helpers = (
                session.query(CooperationHelper)
                .filter(CooperationHelper.last_active_at >= self._now() - timedelta(days=7))
                .count()
            )
            return {
                "total_groups": total,
                "completed": int(counts.get("completed", 0)),
                "waiting": int(counts.get("waiting", 0)),
                "assigned": int(counts.get("assigned", 0)),
                "in_progress": int(counts.get("in_progress", 0)),
                "needs_review": int(counts.get("needs_review", 0)),
                "failed": int(counts.get("failed", 0)),
                "disabled": int(counts.get("disabled", 0)),
                "remaining": int(
                    counts.get("waiting", 0)
                    + counts.get("assigned", 0)
                    + counts.get("in_progress", 0)
                    + counts.get("failed", 0)
                ),
                "total_tasks": total_tasks,
                "tasks_today": tasks_today,
                "helpers": helpers,
                "active_helpers": active_helpers,
                "settings": self.settings(),
                # Phase 2: what the matrix knows right now.
                "needs_fix": len(self.matrix.needs_fix(limit=1000)),
                "open_reports": self.open_reports(),
                "blocked": int(
                    session.query(CooperationGroup)
                    .filter(
                        CooperationGroup.deleted_at.is_(None),
                        CooperationGroup.status.in_(("waiting", "assigned", "in_progress")),
                    )
                    .count()
                ),
                "matrix": self.matrix.counts(),
            }

    def daily_report(self, days: int = 7) -> list[dict[str, Any]]:
        since = self._now() - timedelta(days=max(1, int(days)))
        with self.db.session() as session:
            rows = (
                session.query(
                    func.date(CooperationTask.finished_at),
                    func.count(CooperationTask.id),
                )
                .filter(
                    CooperationTask.status == "completed",
                    CooperationTask.finished_at.isnot(None),
                    CooperationTask.finished_at >= since,
                )
                .group_by(func.date(CooperationTask.finished_at))
                .order_by(func.date(CooperationTask.finished_at))
                .all()
            )
            return [{"date": str(day), "completed": int(count)} for day, count in rows]
