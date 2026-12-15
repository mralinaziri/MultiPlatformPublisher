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
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError

from ..database.clock import utcnow
from ..database.models import Account, Bot, Destination, Setting
from .models import (
    BOT_STATUSES,
    OPEN_TASK_STATUSES,
    CooperationBot,
    CooperationEvent,
    CooperationGroup,
    CooperationGroupBot,
    CooperationHelper,
    CooperationTask,
)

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
    # Empty = every enabled group is in the queue. A list of coop group ids
    # restricts the flow to one campaign (the current 15-group list).
    "campaign_group_ids": [],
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


class CooperationError(ValueError):
    """Owner- or volunteer-facing validation error."""


class CooperationService:
    def __init__(self, db, state=None, *, clock=None) -> None:
        self.db = db
        self.state = state
        self.clock = clock or utcnow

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
        elif key == "campaign_group_ids":
            value = sorted({int(item) for item in (value or []) if int(item) > 0})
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
                        )
                    )
                    imported += 1
                else:
                    if not group.title or group.title == group.external_id:
                        group.title = str(destination.title or group.title)
                    if not group.invite_link and destination.invite_link:
                        group.invite_link = str(destination.invite_link)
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
            .order_by(CooperationBot.id)
            .all()
        )
        return [
            {
                "id": int(bot.id),
                "account_id": bot.account_id,
                "username": bot.username,
                "title": bot.title or bot.username,
                "bot_user_id": bot.bot_user_id,
            }
            for bot in rows
        ]

    def active_bot_profiles(self) -> list[dict[str, Any]]:
        """The bots the cooperation flow asks for, with their display names."""
        with self.db.session() as session:
            return self._active_bots(session)

    def refresh_bot_identity(self, verifier=None) -> dict[str, int]:
        """Ask getMe for each active bot: exact display name and @username.

        The panel labels are working names ("bot2", "sub-1-bot1"); the text a
        volunteer reads must show what Telegram shows. A failed getMe keeps the
        stored values, so the flow never loses a bot because of one bad call.
        """
        if verifier is None:
            return {"updated": 0, "failed": 0}
        updated = failed = 0
        with self.db.session() as session:
            rows = (
                session.query(CooperationBot)
                .filter(CooperationBot.active.is_(True))
                .order_by(CooperationBot.id)
                .all()
            )
            bots = [
                {"id": int(bot.id), "account_id": bot.account_id,
                 "username": bot.username, "bot_user_id": bot.bot_user_id}
                for bot in rows
            ]
        for bot in bots:
            try:
                me = verifier.get_me(bot) or {}
            except Exception:  # noqa: BLE001 - one bad token is not fatal
                me = {}
            user_id = str(me.get("id") or "").strip()
            if not user_id:
                failed += 1
                continue
            username = str(me.get("username") or "").strip().lstrip("@")
            title = str(me.get("first_name") or "").strip()
            with self.db.session() as session:
                row = session.get(CooperationBot, int(bot["id"]))
                if row is None:
                    continue
                if username:
                    row.username = username[:256]
                if title:
                    row.title = title[:256]
                row.bot_user_id = user_id[:32]
                row.last_checked_at = self._now()
                session.commit()
            updated += 1
        return {"updated": updated, "failed": failed}

    def finish_flow(self, telegram_user_id: Any, *, actor: str = "helper") -> dict[str, Any]:
        """«تمام شد»: close the open task and stop sending links.

        The group goes back to the queue, so another volunteer can take it. The
        helper row stays, with the count of groups they already finished.
        """
        user_id = str(telegram_user_id or "").strip()
        released = 0
        done = 0
        with self.db.session() as session:
            helper = (
                session.query(CooperationHelper)
                .filter(CooperationHelper.telegram_user_id == user_id)
                .first()
            )
            if helper is not None:
                done = int(helper.completed_tasks or 0)
                open_tasks = (
                    session.query(CooperationTask)
                    .filter(
                        CooperationTask.helper_id == int(helper.id),
                        CooperationTask.status.in_(OPEN_TASK_STATUSES),
                    )
                    .all()
                )
                for task in open_tasks:
                    group = session.get(CooperationGroup, int(task.group_id))
                    task.status = "cancelled"
                    task.finished_at = self._now()
                    task.last_error = "همکار جریان را تمام کرد"
                    if group is not None and group.status != "completed":
                        group.status = "waiting"
                        group.assigned_helper_id = None
                        group.assigned_at = None
                    released += 1
                helper.last_active_at = self._now()
                session.commit()
        if released:
            self._audit(actor, "coop_flow_finished", "helper", 0,
                        {"open_tasks": released})
        return {"state": "finished", "done": done, "released": released}

    def reject_group(self, telegram_user_id: Any, task_id: int, *,
                     note: str = "", actor: str = "helper") -> dict[str, Any]:
        """«این گروه ربات را قبول نمی‌کند»: the group leaves every queue.

        The open task is cancelled, the group is disabled for the whole
        campaign so no other volunteer is sent there, and the same volunteer
        gets the next group right away.
        """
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
                return {"state": "closed", "task": self.task(int(task.id))}
            group = session.get(CooperationGroup, int(task.group_id))
            group_id = int(task.group_id)
            title = (group.title or group.external_id) if group is not None else ""
            reason = (note or f"ربات را نپذیرفت (همکار {user_id})")[:500]
            task.status = "cancelled"
            task.finished_at = now
            task.last_error = reason
            helper_id = int(helper.id)
            helper.rejected_tasks = int(helper.rejected_tasks or 0) + 1
            helper.last_active_at = now
            if group is not None:
                group.enabled = False
                group.status = "disabled"
                group.assigned_helper_id = None
                group.assigned_at = None
                group.last_error = reason
            session.commit()
        self._audit(actor, "coop_group_rejected", "group", group_id,
                    {"task_id": int(task_id), "title": title})
        outcome = self._assign(helper_id, actor=actor, exclude_group_id=group_id)
        if outcome is None:
            return {"state": "empty", "rejected": title}
        if outcome.get("state") == "no_bots":
            return {"state": "no_bots", "rejected": title}
        return {**outcome, "rejected": title}

    def _presence(self, session, group_ids: list[int]) -> dict[tuple[int, int], str]:
        if not group_ids:
            return {}
        rows = (
            session.query(
                CooperationGroupBot.group_id,
                CooperationGroupBot.bot_id,
                CooperationGroupBot.status,
            )
            .filter(CooperationGroupBot.group_id.in_(group_ids))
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
        campaign = [int(item) for item in (self.setting("campaign_group_ids") or [])]
        query = (
            "SELECT g.id FROM coop_groups g "
            "WHERE g.enabled = 1 AND g.deleted_at IS NULL "
            "AND g.status IN ('waiting','failed') "
            "AND NOT EXISTS ("
            "  SELECT 1 FROM coop_tasks t WHERE t.group_id = g.id "
            "  AND t.status IN ('assigned','in_progress','needs_review')"
            ")"
        )
        params: dict[str, Any] = {"limit": int(limit)}
        if campaign:
            names = []
            for index, group_id in enumerate(campaign):
                names.append(f":g{index}")
                params[f"g{index}"] = group_id
            query += f" AND g.id IN ({', '.join(names)})"
        query += " ORDER BY RANDOM() LIMIT :limit"
        rows = session.execute(text(query), params).fetchall()
        return [int(row[0]) for row in rows]

    def _assign(self, helper_id: int, *, actor: str = "helper",
                exclude_group_id: int | None = None) -> dict[str, Any] | None:
        """Atomically pick one free group and create its task.

        The partial unique index on open tasks is the arbiter: a losing
        concurrent insert raises ``IntegrityError`` and the loop simply tries
        the next random group.
        """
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
                try:
                    task = CooperationTask(
                        group_id=group_id,
                        helper_id=int(helper_id),
                        bot_ids_json=json.dumps([bot["id"] for bot in picked]),
                        status="assigned",
                        assigned_at=self._now(),
                        deadline_at=self._now() + timedelta(minutes=timeout),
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

    def release_expired(self) -> int:
        """Expire overdue tasks and put their groups back in the queue."""
        now = self._now()
        released = 0
        with self.db.session() as session:
            rows = (
                session.query(CooperationTask)
                .filter(
                    CooperationTask.status.in_(OPEN_TASK_STATUSES),
                    CooperationTask.deadline_at.isnot(None),
                    CooperationTask.deadline_at < now,
                )
                .all()
            )
            for task in rows:
                task.status = "expired"
                task.finished_at = now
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
                released += 1
            session.commit()
        if released:
            self._audit("system", "coop_tasks_expired", "task", 0, {"count": released})
        return released

    # ----------------------------------------------------------- verification
    def submit_done(self, telegram_user_id: Any, task_id: int, *,
                    verifier=None, source: str = "helper") -> dict[str, Any]:
        """Volunteer pressed «انجام شد»: verify, never trust the button."""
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
                    "title": bot.title or bot.username,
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
                presence = (
                    session.query(CooperationGroupBot)
                    .filter(
                        CooperationGroupBot.group_id == group_id,
                        CooperationGroupBot.bot_id == int(bot["id"]),
                    )
                    .first()
                )
                if presence is None:
                    presence = CooperationGroupBot(group_id=group_id, bot_id=int(bot["id"]))
                    session.add(presence)
                presence.status = "verified" if status == "verified" else (
                    "missing" if status == "missing" else status
                )
                presence.checked_at = now
                presence.checked_by = source
                presence.note = str(outcome.get("error") or "")[:300]
                if status == "verified":
                    presence.verified_at = presence.verified_at or now
                    verified_ids.append(int(bot["id"]))
                else:
                    pending.append(
                        {
                            "username": bot["username"],
                            "title": str(bot.get("title") or ""),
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
                presence = (
                    session.query(CooperationGroupBot)
                    .filter(
                        CooperationGroupBot.group_id == group.id,
                        CooperationGroupBot.bot_id == bot_id,
                    )
                    .first()
                )
                if presence is None:
                    presence = CooperationGroupBot(group_id=group.id, bot_id=bot_id)
                    session.add(presence)
                presence.status = "verified"
                presence.verified_at = presence.verified_at or now
                presence.checked_at = now
                presence.checked_by = actor
                presence.note = "تأیید دستی مدیر"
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
            session.commit()
        self._audit(actor, "coop_task_approved", "task", task_id, {})
        return {"state": "verified", "group_completed": self.group_completed(group_id)}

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
                "title": bot.title or bot.username,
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
