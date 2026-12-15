"""Phase 5: periodic membership health, removal handling and reconciliation.

Four jobs, one file, because they read the same rows:

* :class:`MembershipHealthChecker` — the periodic read-only pass. One Bot API
  call per (group, bot), spaced by a per-minute budget, and a Flood-Wait answer
  stops the cycle for exactly the delay Telegram asked for.
* :class:`MembershipRemovalWatch` — a bot that left a group becomes work again;
  a bot that came back closes the mission that is no longer needed.
* :class:`MembershipReconciler` — compares the stored group status with the
  stored matrix and fixes the difference. It never invents a verdict: it only
  makes the two stored facts agree, and says how many rows it changed.
* :class:`MembershipRecoveryEngine` — puts every failed cell in one of nine
  categories and takes the one safe action that belongs to it. Nothing here
  tries to get around a Telegram limit or a group administrator.

``dry_run`` in every class means: compute the plan, write nothing.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

from sqlalchemy import func

from ..database.clock import utcnow
from . import audit as coop_audit
from . import scope as coop_scope
from .models import (
    OPEN_TASK_STATUSES,
    BotGroupMembership,
    CooperationBot,
    CooperationGroup,
    CooperationTask,
    MembershipCheck,
)

log = logging.getLogger(__name__)

# The nine categories of the recovery engine, plus the two normal states.
CATEGORY_FA: dict[str, str] = {
    "verified": "عضو تأییدشده",
    "missing": "ربات عضو نیست",
    "bot_removed": "ربات حذف شده",
    "broken_link": "لینک نامعتبر",
    "group_gone": "گروه حذف‌شده",
    "no_rights": "دسترسی ناکافی",
    "private_group": "گروه خصوصی",
    "flood_wait": "محدودیت نرخ (Flood Wait)",
    "token_invalid": "خطای احراز هویت",
    "api_unavailable": "API در دسترس نیست",
    "unknown": "وضعیت نامشخص",
}
CATEGORY_ACTION_FA: dict[str, str] = {
    "verified": "هیچ کاری لازم نیست",
    "missing": "مأموریت افزودن ربات در صف",
    "bot_removed": "مأموریت تازه برای افزودن ربات",
    "broken_link": "لینک دعوت را در پنل اصلاح کن",
    "group_gone": "گروه را بررسی یا از دامنه خارج کن",
    "no_rights": "ربات را ادمین کن یا دسترسی بده",
    "private_group": "لینک دعوت عمومی ثبت کن",
    "flood_wait": "صبر تا پایان پنجره؛ بدون تلاش دوباره",
    "token_invalid": "توکن ربات را تازه کن",
    "api_unavailable": "شبکه/تونل را بررسی کن؛ چرخهٔ بعدی خودکار",
    "unknown": "بررسی دستی مدیر",
}
# Categories the engine may fix by itself (no Telegram call, no risky action).
SAFE_CATEGORIES = {
    "token_invalid", "broken_link", "group_gone", "no_rights", "private_group",
    "unknown", "missing", "bot_removed",
}


def category_of(cell: BotGroupMembership) -> str:
    """One failed cell → one category. Purely from the stored raw answer."""
    status = (cell.status or "").strip()
    code = (cell.error_code or "").strip().lower()
    text = (cell.last_error or "").lower()
    if status == "verified":
        return "verified"
    if code in {"401", "no_token"} or "unauthorized" in text or "token" in text and "invalid" in text:
        return "token_invalid"
    if code == "429" or "flood" in text or "too many requests" in text:
        return "flood_wait"
    if "timeout" in text or "timed out" in text or "unreachable" in text or "connection" in text or "proxy" in text or "socks" in text:
        return "api_unavailable"
    if "private" in text or "invite" in text and "expired" in text:
        return "private_group"
    if status == "unaddable":
        return "broken_link"
    if status == "needs_review" or code == "403" or "not enough rights" in text:
        return "no_rights"
    if status == "bot_removed":
        return "bot_removed"
    if status == "missing":
        return "missing"
    return "unknown"


class MembershipHealthChecker:
    """Read-only periodic pass with a real rate limit and Flood-Wait respect."""

    def __init__(
        self,
        service,
        matrix,
        *,
        clock: Callable[[], Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.service = service
        self.matrix = matrix
        self.clock = clock or utcnow
        self.sleep = sleep

    def _now(self):
        return self.clock()

    def _bots(self, session, bot_scope: str) -> list[dict[str, Any]]:
        query = session.query(CooperationBot).filter(
            CooperationBot.account_id.isnot(None),
            CooperationBot.token_state != "invalid",
        )
        if bot_scope != "all":
            query = query.filter(CooperationBot.active.is_(True))
        rows = query.order_by(CooperationBot.id).all()
        return [
            {
                "id": int(bot.id),
                "account_id": int(bot.account_id),
                "username": bot.username or "",
                "bot_user_id": bot.bot_user_id or "",
            }
            for bot in rows
        ]

    def run(
        self,
        *,
        groups: list[int] | None = None,
        bot_scope: str = "all",
        budget_per_minute: int | None = None,
        source: str = "health",
        dry_run: bool = False,
        max_retry_wait: int = 300,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """One small pass over the domain. ``dry_run`` reports the plan only.

        ``limit`` caps the batch: the groups checked longest ago go first, so
        every group comes round in a few passes instead of one pass that would
        hold the cycle for hours.
        """
        service = self.service
        started = self._now()
        with service.db.session() as session:
            narrowed = coop_scope.invite_only(service)
            if groups is not None:
                ids = [int(value) for value in groups]
            else:
                size = limit
                if size is None:
                    try:
                        size = int(service.setting("health_batch_groups", 10) or 10)
                    except (TypeError, ValueError):
                        size = 10
                query = (
                    session.query(CooperationGroup.id)
                    .filter(*coop_scope.scope_condition(narrowed))
                    .order_by(
                        CooperationGroup.last_checked_at.asc().nullsfirst(),
                        CooperationGroup.id,
                    )
                )
                if size > 0:
                    query = query.limit(size)
                ids = [int(row[0]) for row in query.all()]
            bots = self._bots(session, bot_scope)
        budget = int(
            budget_per_minute
            or service.setting("scan_budget_per_minute", 60)
            or 60
        )
        budget = max(1, budget)
        interval = 60.0 / budget
        spacing = interval * max(1, len(bots))
        summary: dict[str, Any] = {
            "scope_invite_only": narrowed,
            "dry_run": bool(dry_run),
            "groups": len(ids),
            "batch_limit": limit,
            "bots": len(bots),
            "planned_checks": len(ids) * len(bots),
            "budget_per_minute": budget,
            "spacing_seconds": round(spacing, 2),
            "checked_groups": 0,
            "skipped": 0,
            "checks": 0,
            "cells_by_status": {},
            "stopped": False,
            "retry_after": None,
            "errors": [],
            "started_at": started.isoformat(),
            "finished_at": "",
        }
        if dry_run or not ids or not bots:
            summary["finished_at"] = self._now().isoformat()
            return summary

        for index, group_id in enumerate(ids):
            outcome = self.matrix.scan_group(
                group_id, source=source, bots=bots
            )
            if outcome.get("skipped") == "out_of_scope":
                summary["skipped"] += 1
                continue
            if outcome.get("error"):
                summary["errors"].append(
                    {"group_id": group_id, "error": str(outcome["error"])[:120]}
                )
                continue
            summary["checked_groups"] += 1
            if outcome.get("stop_cycle"):
                summary["stopped"] = True
                wait = int(outcome.get("retry_after") or 0)
                summary["retry_after"] = wait
                if wait > 0:
                    # Exactly what Telegram asked for, bounded so one bad answer
                    # cannot freeze the loop for hours.
                    self.sleep(min(wait, max_retry_wait))
                break
            if index + 1 < len(ids) and spacing:
                self.sleep(spacing)

        with service.db.session() as session:
            counts = dict(
                session.query(MembershipCheck.status, func.count())
                .filter(
                    MembershipCheck.created_at >= started,
                    MembershipCheck.source == source,
                )
                .group_by(MembershipCheck.status)
                .all()
            )
        summary["cells_by_status"] = {str(k): int(v) for k, v in counts.items()}
        summary["checks"] = int(sum(counts.values()))
        summary["finished_at"] = self._now().isoformat()
        coop_audit.record(
            service.db,
            actor="health-checker",
            action="health_scan",
            entity_type="scan",
            detail={
                "groups": summary["groups"],
                "bots": summary["bots"],
                "checks": summary["checks"],
                "cells": summary["cells_by_status"],
                "stopped": summary["stopped"],
                "retry_after": summary["retry_after"],
                "scope_invite_only": narrowed,
            },
            now=started,
        )
        return summary


class MembershipRemovalWatch:
    """A removed bot needs work again; a returned bot closes the open mission."""

    def __init__(self, service, db, *, clock=None, notifier=None) -> None:
        self.service = service
        self.db = db
        self.clock = clock or utcnow
        self.notifier = notifier if notifier is not None else getattr(
            service, "notifier", None
        )

    def _now(self):
        return self.clock()

    def handle(
        self, *, groups: list[int] | None = None, dry_run: bool = False,
        actor: str = "removal-watch",
    ) -> dict[str, Any]:
        service = self.service
        with self.db.session() as session:
            narrowed = coop_scope.invite_only(service)
            ids = (
                [int(value) for value in groups]
                if groups is not None
                else coop_scope.scoped_group_ids(session, narrowed)
            )
            rows = (
                session.query(BotGroupMembership)
                .filter(BotGroupMembership.group_id.in_(ids or [0]))
                .all()
            )
        removed = [row for row in rows if (row.status or "") == "bot_removed"]
        result: dict[str, Any] = {
            "dry_run": bool(dry_run),
            "groups": len(ids),
            "removed_cells": len(removed),
            "reopened_groups": 0,
            "planned_missions": 0,
            "closed_tasks": 0,
            "notices": 0,
            "details": [],
        }
        seen_groups: set[int] = set()
        for cell in removed:
            group_id = int(cell.group_id)
            seen_groups.add(group_id)
            result["details"].append(
                {"group_id": group_id, "bot_id": int(cell.bot_id), "action": "needs_mission"}
            )
        if removed and not dry_run:
            for group_id in seen_groups:
                with self.db.session() as session:
                    group = session.get(CooperationGroup, group_id)
                    if group is None or group.deleted_at is not None or not group.enabled:
                        continue
                    open_tasks = (
                        session.query(CooperationTask)
                        .filter(
                            CooperationTask.group_id == group_id,
                            CooperationTask.status.in_(OPEN_TASK_STATUSES),
                        )
                        .count()
                    )
                    if not open_tasks:
                        # A removed bot means the group is no longer complete:
                        # it goes back to the queue with a fresh need.
                        group.status = "waiting"
                        group.completed_at = None
                        group.assigned_helper_id = None
                        result["planned_missions"] += 1
                        result["reopened_groups"] += 1
                    session.commit()
                coop_audit.record(
                    self.db, actor=actor, action="bot_removed_needs_mission",
                    entity_type="group", entity_id=group_id, group_id=group_id,
                )
                if self.notifier is not None:
                    day = self._now().strftime("%Y%m%d")
                    if self.notifier.queue_admin(
                        kind="bot_removed",
                        dedupe_key=f"removed:{group_id}:{day}",
                        text=(
                            f"⚠️ یک ربات از گروه «{group.title or group.external_id}» "
                            "حذف شده است. گروه به صف برگشت و مأموریت تازه لازم دارد."
                        ),
                        group_id=group_id,
                    ):
                        result["notices"] += 1

        # A bot that is back: an open mission for a fully verified group is
        # closed, because nothing is left to do (and nobody is credited).
        with self.db.session() as session:
            bots = self.service._active_bots(session)  # noqa: SLF001 - same package
            bot_ids = [bot["id"] for bot in bots]
            for group_id in ids:
                if not bot_ids:
                    break
                verified = {
                    int(row.bot_id)
                    for row in session.query(BotGroupMembership)
                    .filter(
                        BotGroupMembership.group_id == group_id,
                        BotGroupMembership.status == "verified",
                    )
                    .all()
                }
                if not set(bot_ids).issubset(verified):
                    continue
                group = session.get(CooperationGroup, group_id)
                open_tasks = (
                    session.query(CooperationTask)
                    .filter(
                        CooperationTask.group_id == group_id,
                        CooperationTask.status.in_(OPEN_TASK_STATUSES),
                    )
                    .all()
                )
                if not open_tasks:
                    continue
                if dry_run:
                    result["closed_tasks"] += len(open_tasks)
                    continue
                now = self._now()
                for task in open_tasks:
                    task.status = "cancelled"
                    task.finished_at = now
                    task.released_at = now
                    task.release_reason = "verified_by_scan"
                    task.last_error = "همهٔ ربات‌ها تأیید شده‌اند؛ مأموریت بسته شد"
                if group is not None:
                    group.status = "completed"
                    group.completed_at = group.completed_at or now
                    group.assigned_helper_id = None
                    group.last_error = None
                session.commit()
                result["closed_tasks"] += len(open_tasks)
                coop_audit.record(
                    self.db, actor=actor, action="mission_closed_verified",
                    entity_type="group", entity_id=group_id, group_id=group_id,
                    detail={"tasks": len(open_tasks)},
                )
        return result


class MembershipReconciler:
    """Make the stored group status agree with the stored matrix."""

    def __init__(self, service, db, *, clock=None) -> None:
        self.service = service
        self.db = db
        self.clock = clock or utcnow

    def _now(self):
        return self.clock()

    def reconcile(
        self, *, groups: list[int] | None = None, dry_run: bool = False,
        actor: str = "reconcile",
    ) -> dict[str, Any]:
        service = self.service
        fixed: list[dict[str, Any]] = []
        result: dict[str, Any] = {
            "dry_run": bool(dry_run),
            "groups": 0,
            "fixed": 0,
            "changes": fixed,
        }
        with self.db.session() as session:
            narrowed = coop_scope.invite_only(service)
            ids = (
                [int(value) for value in groups]
                if groups is not None
                else coop_scope.scoped_group_ids(session, narrowed)
            )
            bots = service._active_bots(session)  # noqa: SLF001 - same package
        result["groups"] = len(ids)
        bot_ids = {int(bot["id"]) for bot in bots}
        if not bot_ids:
            return result
        for group_id in ids:
            with self.db.session() as session:
                group = session.get(CooperationGroup, group_id)
                if group is None or group.deleted_at is not None:
                    continue
                verified = {
                    int(row.bot_id)
                    for row in session.query(BotGroupMembership)
                    .filter(
                        BotGroupMembership.group_id == group_id,
                        BotGroupMembership.status == "verified",
                    )
                    .all()
                }
                complete = bot_ids.issubset(verified)
                open_tasks = (
                    session.query(CooperationTask)
                    .filter(
                        CooperationTask.group_id == group_id,
                        CooperationTask.status.in_(OPEN_TASK_STATUSES),
                    )
                    .all()
                )
                changes: list[str] = []
                if complete:
                    if group.status != "completed":
                        changes.append("status_completed")
                    if open_tasks:
                        changes.append("close_open_tasks")
                elif group.status == "completed":
                    changes.append("status_waiting")
                if not changes:
                    continue
                fixed.append(
                    {"group_id": group_id, "changes": changes,
                     "status_before": group.status}
                )
                if dry_run:
                    continue
                now = self._now()
                if "status_completed" in changes or "close_open_tasks" in changes:
                    for task in open_tasks:
                        task.status = "cancelled"
                        task.finished_at = now
                        task.released_at = now
                        task.release_reason = "reconciled"
                        task.last_error = "گروه با ماتریس هم‌تراز شد؛ مأموریت لازم نبود"
                    group.status = "completed"
                    group.completed_at = group.completed_at or now
                    group.assigned_helper_id = None
                    group.last_error = None
                if "status_waiting" in changes:
                    group.status = "waiting"
                    group.assigned_helper_id = None
                    group.completed_at = None
                    group.last_error = "ماتریس می‌گوید گروه کامل نیست"
                session.commit()
            coop_audit.record(
                self.db, actor=actor, action="reconciled",
                entity_type="group", entity_id=group_id, group_id=group_id,
                detail={"changes": changes},
            )
        result["fixed"] = len(fixed)
        return result


class MembershipRecoveryEngine:
    """Classify every failed cell and take its one safe action."""

    def __init__(self, service, db, *, clock=None, notifier=None) -> None:
        self.service = service
        self.db = db
        self.clock = clock or utcnow
        self.notifier = notifier if notifier is not None else getattr(
            service, "notifier", None
        )

    def _now(self):
        return self.clock()

    def classify(self, *, groups: list[int] | None = None) -> dict[str, Any]:
        service = self.service
        with self.db.session() as session:
            narrowed = coop_scope.invite_only(service)
            ids = (
                [int(value) for value in groups]
                if groups is not None
                else coop_scope.scoped_group_ids(session, narrowed)
            )
            cells = (
                session.query(BotGroupMembership)
                .filter(BotGroupMembership.group_id.in_(ids or [0]))
                .all()
            )
            bots = {
                int(row[0]): (row[1] or str(row[0]))
                for row in session.query(CooperationBot.id, CooperationBot.username).all()
            }
        counts: dict[str, int] = {}
        rows: list[dict[str, Any]] = []
        for cell in cells:
            category = category_of(cell)
            counts[category] = counts.get(category, 0) + 1
            if category in {"verified"}:
                continue
            rows.append(
                {
                    "group_id": int(cell.group_id),
                    "bot_id": int(cell.bot_id),
                    "bot": bots.get(int(cell.bot_id), ""),
                    "category": category,
                    "category_fa": CATEGORY_FA.get(category, category),
                    "action_fa": CATEGORY_ACTION_FA.get(category, ""),
                    "error_code": cell.error_code or "",
                    "error": (cell.last_error or "")[:160],
                    "attempts": int(cell.attempt_count or 0),
                    "checked_at": cell.checked_at.isoformat() if cell.checked_at else "",
                }
            )
        return {
            "groups": len(ids),
            "cells": len(cells),
            "categories": counts,
            "categories_fa": {key: CATEGORY_FA.get(key, key) for key in counts},
            "rows": rows[:300],
        }

    def apply(self, *, dry_run: bool = False, actor: str = "recovery") -> dict[str, Any]:
        """Take the safe action of each category. No Telegram call, ever."""
        report = self.classify()
        acted: list[dict[str, Any]] = []
        owner_actions: list[str] = []
        notices = 0
        token_bots: set[int] = set()
        group_categories: dict[int, set[str]] = {}
        for row in report["rows"]:
            category = row["category"]
            if category == "token_invalid":
                token_bots.add(int(row["bot_id"]))
            elif category in {"broken_link", "group_gone", "no_rights", "private_group", "unknown"}:
                group_categories.setdefault(int(row["group_id"]), set()).add(category)
            elif category in {"missing", "bot_removed"}:
                group_categories.setdefault(int(row["group_id"]), set()).add("needs_mission")

        now = self._now()
        if token_bots and not dry_run:
            with self.db.session() as session:
                for bot_id in token_bots:
                    bot = session.get(CooperationBot, bot_id)
                    if bot is None or bot.token_state == "invalid":
                        continue
                    bot.token_state = "invalid"
                    bot.last_error_code = "401"
                    bot.last_error = "توکن ربات نامعتبر است؛ مأموریت تازه صادر نمی‌شود"
                    session.commit()
                    acted.append({"type": "token_invalid", "bot_id": bot_id})
                day = now.strftime("%Y%m%d")
                if self.notifier is not None and self.notifier.queue_admin(
                    kind="token_invalid",
                    dedupe_key=f"token-invalid:{day}:{len(token_bots)}",
                    text=(
                        f"🔑 توکن {len(token_bots)} ربات نامعتبر است. تا تازه شدن توکن، "
                        "برای این ربات‌ها مأموریت صادر نمی‌شود."
                    ),
                ):
                    notices += 1
        for bot_id in sorted(token_bots):
            owner_actions.append(f"توکن ربات #{bot_id} را تازه کن")

        if group_categories:
            with self.db.session() as session:
                for group_id, categories in group_categories.items():
                    group = session.get(CooperationGroup, group_id)
                    if group is None or group.deleted_at is not None:
                        continue
                    label = ", ".join(
                        CATEGORY_FA.get(name, name) for name in sorted(categories)
                    )
                    if "needs_mission" in categories and not dry_run:
                        if group.status != "completed":
                            group.status = "waiting"
                        session.commit()
                        continue
                    if "needs_mission" in categories:
                        continue
                    if dry_run:
                        acted.append(
                            {"type": "group_needs_review", "group_id": group_id,
                             "categories": sorted(categories)}
                        )
                        continue
                    group.status = "needs_review"
                    group.last_error = label[:300]
                    session.commit()
                    acted.append(
                        {"type": "group_needs_review", "group_id": group_id,
                         "categories": sorted(categories)}
                    )
            if not dry_run and self.notifier is not None:
                day = now.strftime("%Y%m%d")
                if self.notifier.queue_admin(
                    kind="membership_recovery",
                    dedupe_key=f"recovery:{day}:{len(group_categories)}",
                    text=(
                        f"🧭 {len(group_categories)} گروه نیازمند بررسی مدیر شد "
                        "(لینک، دسترسی یا وضعیت نامشخص). جزئیات در «مرکز خطاها»."
                    ),
                ):
                    notices += 1
        if token_bots or group_categories:
            coop_audit.record(
                self.db, actor=actor,
                action="recovery_applied" if not dry_run else "recovery_planned",
                entity_type="scan",
                detail={
                    "token_bots": len(token_bots),
                    "groups": len(group_categories),
                    "dry_run": bool(dry_run),
                },
                now=now,
            )
        return {
            "dry_run": bool(dry_run),
            "applied": len(acted),
            "categories": report["categories"],
            "actions": acted[:200],
            "owner_actions": owner_actions,
            "notices": notices,
            "safe_categories": sorted(SAFE_CATEGORIES),
        }
