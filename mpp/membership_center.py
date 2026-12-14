"""Membership Command Center: the owner's read/write API for cooperation.

Phase 4. Every number this module returns comes from the real database
(``coop_groups``, ``coop_bots``, ``coop_tasks``, ``coop_reports`` and the
canonical ``bot_group_memberships`` matrix). Nothing is invented and no sample
row is ever produced.

Security contract:

* No bot token is read into any payload. A bot row carries only ids, usernames
  and stored statuses; the token stays encrypted in the credential store.
* The three actions that would talk to Telegram (a token health check, a live
  connection test, a group membership re-check) refuse to run unless the owner
  grants permission for that request (``allow_telegram``). The refusal is a
  normal answer with the exact sentence, so the panel can show it.
* Reads never write. Writes go through the cooperation service, so each change
  keeps its audit entry and its business rules.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from sqlalchemy import func, text

from .cooperation import audit as coop_audit
from .cooperation import scope as coop_scope
from .cooperation.automation import SWITCHES, SmartQueue
from .cooperation.models import (
    CELL_STATUSES_FA,
    OPEN_TASK_STATUSES,
    BotGroupMembership,
    CooperationBot,
    CooperationGroup,
    CooperationHelper,
    CooperationReport,
    CooperationTask,
    MembershipCheck,
    MembershipEvent,
)
from .database.clock import utcnow

# Shown verbatim by the panel when an action needs the owner's go-ahead.
NOT_ALLOWED_FA = "اجرا نشد — نیاز به اجازهٔ مالک"

GROUP_STATUS_FA: dict[str, str] = {
    "waiting": "در انتظار",
    "assigned": "تخصیص‌یافته",
    "in_progress": "در حال انجام",
    "completed": "تکمیل‌شده",
    "needs_review": "نیازمند بررسی",
    "failed": "ناموفق",
    "disabled": "غیرفعال",
}
TASK_STATUS_FA: dict[str, str] = {
    "assigned": "تخصیص‌یافته",
    "in_progress": "در حال انجام",
    "needs_review": "نیازمند بررسی",
    "completed": "تکمیل‌شده",
    "failed": "ناموفق",
    "expired": "منقضی",
    "cancelled": "آزادشده",
}
REPORT_STATUS_FA: dict[str, str] = {
    "open": "باز",
    "accepted": "پذیرفته‌شده",
    "dismissed": "ردشده",
}
BOT_STATE_FA: dict[str, str] = {
    "missing": "تأییدنشده",
    "verified": "تأییدشده",
    "unknown": "نامشخص",
    "bot_removed": "ربات حذف‌شده",
    "unaddable": "غیرقابل‌افزودن",
    "needs_review": "نیازمند بررسی مدیر",
}

# Read views the panel may ask for.
VIEWS: tuple[str, ...] = (
    "summary", "bots", "groups", "matrix", "tasks", "analytics", "errors",
    "helper", "control", "health", "reputation", "audit", "recovery",
    "integration",
)


def _iso(value: Any) -> str:
    return value.isoformat() if value is not None else ""


def _first(query: dict[str, list[str]], key: str, default: str = "") -> str:
    values = query.get(key) or []
    return str(values[0]) if values else default


def _like(text: str, needle: str) -> bool:
    return needle in str(text or "").lower()


class MembershipCommandCenter:
    """Reads and owner actions over the cooperation tables."""

    def __init__(self, app) -> None:
        self.app = app
        self.service = getattr(app, "cooperation", None)

    # ------------------------------------------------------------------ utils
    def _require_service(self):
        if self.service is None:
            raise ValueError("ماژول همکاری در این برنامه فعال نیست")
        return self.service

    @staticmethod
    def _bots(session) -> list[dict[str, Any]]:
        rows = session.query(CooperationBot).order_by(CooperationBot.id).all()
        return [
            {
                "id": int(bot.id),
                "account_id": int(bot.account_id) if bot.account_id else None,
                "username": bot.username or "",
                "bot_user_id": bot.bot_user_id or "",
                "title": bot.title or bot.username or f"ربات #{bot.id}",
                "active": bool(bot.active),
                "token_state": bot.token_state or "",
                "last_error_code": bot.last_error_code or "",
                "last_error": bot.last_error or "",
                "can_join_groups": bot.can_join_groups,
                "last_checked_at": _iso(bot.last_checked_at),
            }
            for bot in rows
        ]

    @staticmethod
    def _cells(session, group_ids: list[int] | None = None):
        query = session.query(BotGroupMembership)
        if group_ids is not None:
            if not group_ids:
                return {}
            query = query.filter(BotGroupMembership.group_id.in_(list(group_ids)))
        return {
            (int(cell.group_id), int(cell.bot_id)): cell for cell in query.all()
        }

    @staticmethod
    def _cell_payload(cell) -> dict[str, Any]:
        if cell is None:
            return {
                "status": "missing",
                "status_fa": "بررسی‌نشده",
                "checked": False,
                "checked_at": "",
                "attempts": 0,
                "error_code": "",
                "error": "",
                "source": "",
            }
        status = cell.status or "unknown"
        return {
            "status": status,
            "status_fa": CELL_STATUSES_FA.get(status, status),
            "checked": cell.checked_at is not None,
            "checked_at": _iso(cell.checked_at),
            "attempts": int(cell.attempt_count or 0),
            "error_code": cell.error_code or "",
            "error": cell.last_error or "",
            "source": cell.source or "",
        }

    # --------------------------------------------------------------- summary
    def summary(self) -> dict[str, Any]:
        """Every counter of the main dashboard, from stored rows only.

        Phase 5: while ``coop.domain_invite_only`` is on, every number here is
        limited to the groups that carry an invite link. The rest stay stored
        and are reported once as ``groups_out_of_scope``.
        """
        narrowed = coop_scope.invite_only(self.service)
        with self.app.db.session() as session:
            all_groups = (
                session.query(
                    CooperationGroup.id,
                    CooperationGroup.enabled,
                    CooperationGroup.invite_link,
                )
                .filter(CooperationGroup.deleted_at.is_(None))
                .all()
            )
            groups = [
                (int(row[0]), bool(row[1]))
                for row in all_groups
                if not narrowed or (row[2] or "").strip()
            ]
            groups_all = len(all_groups)
            group_ids = [group_id for group_id, _enabled in groups]
            enabled_ids = [group_id for group_id, enabled in groups if enabled]
            bots = self._bots(session)
            active_bot_ids = {
                bot["id"] for bot in bots
                if bot["active"] and bot["token_state"] != "invalid"
            }
            scoped = BotGroupMembership.group_id.in_(group_ids or [0])
            cells = {
                (int(gid), int(bid)): str(status)
                for gid, bid, status in session.query(
                    BotGroupMembership.group_id,
                    BotGroupMembership.bot_id,
                    BotGroupMembership.status,
                ).filter(scoped).all()
            }
            by_status = dict(
                session.query(BotGroupMembership.status, func.count())
                .filter(scoped)
                .group_by(BotGroupMembership.status)
                .all()
            )
            tasks = dict(
                session.query(CooperationTask.status, func.count())
                .group_by(CooperationTask.status)
                .all()
            )
            helpers_total = int(session.query(func.count(CooperationHelper.id)).scalar() or 0)
            active_since = utcnow() - timedelta(days=30)
            helpers_active = int(
                session.query(func.count(CooperationHelper.id))
                .filter(
                    CooperationHelper.status == "active",
                    CooperationHelper.last_active_at >= active_since,
                )
                .scalar()
                or 0
            )
            open_reports = int(
                session.query(func.count(CooperationReport.id))
                .filter(CooperationReport.status == "open")
                .scalar()
                or 0
            )
            groups_completed = int(
                session.query(func.count(CooperationGroup.id))
                .filter(
                    CooperationGroup.deleted_at.is_(None),
                    CooperationGroup.status == "completed",
                )
                .scalar()
                or 0
            )

        verified_by_group: dict[int, set[int]] = {}
        for (gid, bid), status in cells.items():
            if status == "verified":
                verified_by_group.setdefault(gid, set()).add(bid)

        problem_groups = 0
        if active_bot_ids:
            for group_id in enabled_ids:
                if verified_by_group.get(group_id, set()) != active_bot_ids:
                    problem_groups += 1

        verified = int(by_status.get("verified", 0))
        missing = int(by_status.get("missing", 0)) + int(by_status.get("bot_removed", 0))
        unknown = int(by_status.get("unknown", 0))
        unaddable = int(by_status.get("unaddable", 0))
        needs_review = int(by_status.get("needs_review", 0))
        required = len(enabled_ids) * len(active_bot_ids)
        return {
            "domain_invite_only": narrowed,
            "domain_label_fa": coop_scope.SCOPE_LABEL_FA if narrowed else coop_scope.ALL_LABEL_FA,
            "groups_total": len(group_ids),
            "groups_all": groups_all,
            "groups_out_of_scope": groups_all - len(group_ids),
            "groups_enabled": len(enabled_ids),
            "groups_completed": groups_completed,
            "problem_groups": problem_groups,
            "bots_total": len(bots),
            "bots_active": len(active_bot_ids),
            "memberships_required": required,
            "memberships_verified": verified,
            "memberships_missing": missing,
            "memberships_unknown": unknown,
            "memberships_unaddable": unaddable,
            "memberships_needs_review": needs_review,
            "memberships_checked_cells": int(sum(by_status.values())),
            "missions_active": sum(
                int(tasks.get(name, 0)) for name in OPEN_TASK_STATUSES
            ),
            "missions_completed": int(tasks.get("completed", 0)),
            "missions_expired": int(tasks.get("expired", 0)),
            "missions_needs_review": int(tasks.get("needs_review", 0)),
            "helpers_total": helpers_total,
            "helpers_active": helpers_active,
            "open_reports": open_reports,
            "note": (
                "هیچ ربات فعالی ثبت نشده؛ تا یک ربات فعال نشود شمارندهٔ گروه‌های "
                "مشکل‌دار صفر می‌ماند."
                if not active_bot_ids else ""
            ),
            "generated_at": utcnow().isoformat(),
        }

    # ------------------------------------------------------------------ bots
    def bots_view(self, *, search: str = "", state: str = "all") -> dict[str, Any]:
        needle = search.strip().lower()
        with self.app.db.session() as session:
            bots = self._bots(session)
            group_ids = [
                int(row[0]) for row in session.query(CooperationGroup.id)
                .filter(CooperationGroup.deleted_at.is_(None))
                .all()
            ]
            cells = self._cells(session, group_ids)
        per_bot: dict[int, dict[str, int]] = {}
        per_bot_errors: dict[int, list[str]] = {}
        for (group_id, bot_id), cell in cells.items():
            counts = per_bot.setdefault(bot_id, {})
            counts[cell.status] = counts.get(cell.status, 0) + 1
            if cell.status != "verified" and (cell.last_error or ""):
                per_bot_errors.setdefault(bot_id, []).append(cell.last_error)
        rows: list[dict[str, Any]] = []
        for bot in bots:
            counts = per_bot.get(bot["id"], {})
            verified = int(counts.get("verified", 0))
            missing = int(counts.get("missing", 0)) + int(counts.get("bot_removed", 0))
            unknown = int(counts.get("unknown", 0))
            errors = per_bot_errors.get(bot["id"], [])
            row = {
                **bot,
                "groups_total": len(group_ids),
                "groups_verified": verified,
                "groups_missing": missing,
                "groups_unknown": unknown,
                "error_count": len(errors),
                "last_error": bot["last_error"] or (errors[0] if errors else ""),
            }
            if state == "active" and not row["active"]:
                continue
            if state == "inactive" and row["active"]:
                continue
            if state == "error" and not (row["error_count"] or row["last_error"]
                                         or row["token_state"] not in ("", "ok")):
                continue
            if needle and not (
                _like(row["username"], needle)
                or _like(row["title"], needle)
                or needle == str(row["id"])
            ):
                continue
            rows.append(row)
        return {"rows": rows, "total": len(bots), "state": state, "search": search}

    # ---------------------------------------------------------------- groups
    def groups_view(
        self, *, search: str = "", status: str = "all", only: str = "all",
        scope_filter: str = "all",
    ) -> dict[str, Any]:
        needle = search.strip().lower()
        with self.app.db.session() as session:
            query = session.query(CooperationGroup).filter(
                CooperationGroup.deleted_at.is_(None)
            )
            if scope_filter == "invite":
                # Phase 5 filter: only groups the collection can actually open.
                query = query.filter(CooperationGroup.invite_link.isnot(None))
                query = query.filter(CooperationGroup.invite_link != "")
            if status and status != "all":
                query = query.filter(CooperationGroup.status == status)
            groups = query.order_by(CooperationGroup.id.desc()).limit(500).all()
            group_ids = [int(group.id) for group in groups]
            bots = self._bots(session)
            active_bots = [bot for bot in bots if bot["active"]]
            cells = self._cells(session, group_ids)
            helpers = {
                int(row[0]): (row[1] or row[2] or str(row[0]))
                for row in session.query(
                    CooperationHelper.id,
                    CooperationHelper.full_name,
                    CooperationHelper.username,
                ).filter(CooperationHelper.id.in_(
                    [int(g.assigned_helper_id) for g in groups if g.assigned_helper_id]
                    or [0]
                )).all()
            }
            report_counts: dict[int, int] = {}
            if group_ids:
                report_counts = {
                    int(gid): int(count)
                    for gid, count in session.query(
                        CooperationReport.group_id, func.count()
                    )
                    .filter(
                        CooperationReport.group_id.in_(group_ids),
                        CooperationReport.status == "open",
                    )
                    .group_by(CooperationReport.group_id)
                    .all()
                }
        rows: list[dict[str, Any]] = []
        for group in groups:
            group_id = int(group.id)
            cell_row = {
                bot["id"]: (cells.get((group_id, bot["id"])).status
                            if cells.get((group_id, bot["id"])) else "missing")
                for bot in active_bots
            }
            verified = [bid for bid, st in cell_row.items() if st == "verified"]
            missing_bots = [
                {"id": bot["id"], "username": bot["username"]}
                for bot in active_bots
                if cell_row.get(bot["id"]) != "verified"
            ]
            complete = bool(active_bots) and not missing_bots
            reports = int(report_counts.get(group_id, 0))
            row = {
                "id": group_id,
                "title": group.title or group.external_id,
                "external_id": group.external_id or "",
                "invite_link": group.invite_link or "",
                "enabled": bool(group.enabled),
                "status": group.status or "",
                "status_fa": GROUP_STATUS_FA.get(group.status or "", group.status or ""),
                "id_kind": group.id_kind or "unknown",
                "assignable": (group.id_kind or "") in ("username", "chat_id"),
                "priority": int(group.priority or 0),
                "bots_total": len(active_bots),
                "bots_verified": len(verified),
                "bots_missing": len(missing_bots),
                "missing_bots": missing_bots,
                "complete": complete,
                "reports_open": reports,
                "assigned_helper": helpers.get(int(group.assigned_helper_id or 0), ""),
                "assigned_helper_id": group.assigned_helper_id,
                "last_error": group.last_error or "",
                "last_checked_at": _iso(group.last_checked_at),
                "completed_at": _iso(group.completed_at),
            }
            if needle and not (
                _like(row["title"], needle)
                or _like(row["external_id"], needle)
                or needle == str(group_id)
            ):
                continue
            if only == "problem" and complete:
                continue
            if only == "complete" and not complete:
                continue
            if only == "report" and not reports:
                continue
            if only == "unassignable" and row["assignable"]:
                continue
            rows.append(row)
        return {"rows": rows, "total": len(rows), "status": status, "only": only}

    # ---------------------------------------------------------------- matrix
    def matrix_view(
        self, *, search: str = "", only: str = "all", scope_filter: str = "all"
    ) -> dict[str, Any]:
        needle = search.strip().lower()
        with self.app.db.session() as session:
            bots = self._bots(session)
            active_bots = [
                bot for bot in bots
                if bot["active"] and bot["token_state"] != "invalid"
            ]
            query = session.query(CooperationGroup).filter(
                CooperationGroup.deleted_at.is_(None)
            )
            if scope_filter == "invite":
                query = query.filter(CooperationGroup.invite_link.isnot(None))
                query = query.filter(CooperationGroup.invite_link != "")
            groups = query.order_by(CooperationGroup.id.desc()).limit(200).all()
            cells = self._cells(session, [int(group.id) for group in groups])
        rows: list[dict[str, Any]] = []
        for group in groups:
            group_id = int(group.id)
            cell_rows = []
            for bot in active_bots:
                payload = self._cell_payload(cells.get((group_id, bot["id"])))
                cell_rows.append({"bot_id": bot["id"], **payload})
            unverified = [cell for cell in cell_rows if cell["status"] != "verified"]
            row = {
                "id": group_id,
                "title": group.title or group.external_id,
                "external_id": group.external_id or "",
                "status": group.status or "",
                "status_fa": GROUP_STATUS_FA.get(group.status or "", group.status or ""),
                "assignable": (group.id_kind or "") in ("username", "chat_id"),
                "bots_total": len(cell_rows),
                "bots_verified": len(cell_rows) - len(unverified),
                "cells": cell_rows,
            }
            if needle and not (
                _like(row["title"], needle)
                or _like(row["external_id"], needle)
                or needle == str(group_id)
            ):
                continue
            if only != "all":
                if only == "problem":
                    if not unverified:
                        continue
                elif not any(cell["status"] == only for cell in cell_rows):
                    continue
            rows.append(row)
        columns = [
            {"id": bot["id"], "username": bot["username"], "title": bot["title"]}
            for bot in active_bots
        ]
        return {
            "rows": rows,
            "columns": columns,
            "statuses": dict(CELL_STATUSES_FA),
            "only": only,
            "bots_active": len(active_bots),
        }

    # ----------------------------------------------------------------- tasks
    def tasks_view(
        self, *, status: str = "all", search: str = "", helper_id: int | None = None
    ) -> dict[str, Any]:
        needle = search.strip().lower()
        with self.app.db.session() as session:
            query = session.query(CooperationTask)
            if helper_id is not None:
                query = query.filter(CooperationTask.helper_id == int(helper_id))
            if status == "active":
                query = query.filter(CooperationTask.status.in_(OPEN_TASK_STATUSES))
            elif status and status != "all":
                query = query.filter(CooperationTask.status == status)
            tasks = query.order_by(CooperationTask.id.desc()).limit(300).all()
            groups = {
                int(row[0]): (row[1], row[2])
                for row in session.query(
                    CooperationGroup.id, CooperationGroup.title,
                    CooperationGroup.external_id,
                ).all()
            }
            helpers = {
                int(row[0]): (row[1] or row[2] or str(row[0]), str(row[2] or ""))
                for row in session.query(
                    CooperationHelper.id, CooperationHelper.full_name,
                    CooperationHelper.telegram_user_id,
                ).all()
            }
            bot_names = {
                int(row[0]): (row[1] or str(row[0]))
                for row in session.query(CooperationBot.id, CooperationBot.username).all()
            }
        rows: list[dict[str, Any]] = []
        for task in tasks:
            title, external_id = groups.get(int(task.group_id), ("", ""))
            helper_label, telegram_user_id = helpers.get(
                int(task.helper_id), (f"#{task.helper_id}", "")
            )
            try:
                bot_ids = [int(value) for value in json.loads(task.bot_ids_json or "[]")]
            except (TypeError, ValueError):
                bot_ids = []
            row = {
                "id": int(task.id),
                "group_id": int(task.group_id),
                "title": title or external_id,
                "external_id": external_id,
                "helper_id": int(task.helper_id),
                "helper": helper_label,
                "telegram_user_id": telegram_user_id,
                "bots": [bot_names.get(bot_id, str(bot_id)) for bot_id in bot_ids],
                "status": task.status or "",
                "status_fa": TASK_STATUS_FA.get(task.status or "", task.status or ""),
                "assigned_at": _iso(task.assigned_at),
                "expires_at": _iso(task.expires_at or task.deadline_at),
                "finished_at": _iso(task.finished_at),
                "attempts": int(task.attempts or 0),
                "last_error": task.last_error or "",
            }
            if needle and not (
                _like(row["title"], needle)
                or _like(row["helper"], needle)
                or needle == str(row["id"])
                or needle in row["telegram_user_id"]
            ):
                continue
            rows.append(row)
        counts = {
            "active": sum(1 for row in rows if row["status"] in OPEN_TASK_STATUSES),
            "completed": sum(1 for row in rows if row["status"] == "completed"),
            "expired": sum(1 for row in rows if row["status"] == "expired"),
            "needs_review": sum(1 for row in rows if row["status"] == "needs_review"),
        }
        return {"rows": rows, "counts": counts, "status": status}

    # --------------------------------------------------------------- helper
    def helper_view(self, helper_id: int) -> dict[str, Any]:
        """One volunteer's record: profile, missions and claims."""
        with self.app.db.session() as session:
            helper = session.get(CooperationHelper, int(helper_id))
            if helper is None:
                raise ValueError("همکار پیدا نشد")
            info = {
                "id": int(helper.id),
                "name": helper.full_name or helper.username
                or helper.telegram_user_id or f"#{helper.id}",
                "username": helper.username or "",
                "telegram_user_id": helper.telegram_user_id or "",
                "status": helper.status or "",
                "completed": int(helper.completed_tasks or 0),
                "rejected": int(helper.rejected_tasks or 0),
                "last_active_at": _iso(helper.last_active_at),
                "created_at": _iso(helper.created_at),
            }
            reports = (
                session.query(CooperationReport)
                .filter(CooperationReport.helper_id == int(helper_id))
                .order_by(CooperationReport.id.desc())
                .limit(20)
                .all()
            )
            report_rows = [
                {
                    "id": int(row.id),
                    "group_id": int(row.group_id or 0),
                    "reason": row.reason or "",
                    "note": row.note or "",
                    "status": row.status or "",
                    "status_fa": REPORT_STATUS_FA.get(row.status or "", row.status or ""),
                    "created_at": _iso(row.created_at),
                }
                for row in reports
            ]
        return {
            "helper": info,
            "tasks": self.tasks_view(status="all", helper_id=int(helper_id))["rows"],
            "reports": report_rows,
        }

    # ------------------------------------------------------------- analytics
    def analytics_view(self, *, days: int = 7) -> dict[str, Any]:
        days = max(1, min(90, int(days)))
        now = utcnow()
        since = now - timedelta(days=days)
        with self.app.db.session() as session:
            tasks = (
                session.query(
                    CooperationTask.status,
                    CooperationTask.assigned_at,
                    CooperationTask.finished_at,
                )
                .all()
            )
            verified_cells = int(
                session.query(func.count(BotGroupMembership.id))
                .filter(BotGroupMembership.status == "verified")
                .scalar()
                or 0
            )
            groups_completed = int(
                session.query(func.count(CooperationGroup.id))
                .filter(
                    CooperationGroup.deleted_at.is_(None),
                    CooperationGroup.status == "completed",
                )
                .scalar()
                or 0
            )
            reports = dict(
                session.query(CooperationReport.status, func.count())
                .group_by(CooperationReport.status)
                .all()
            )
            recent = (
                session.query(CooperationTask.status, func.count())
                .filter(CooperationTask.finished_at >= since)
                .group_by(CooperationTask.status)
                .all()
            )
            recent_counts = {str(key): int(value) for key, value in recent}
            helpers = (
                session.query(CooperationHelper)
                .order_by(CooperationHelper.completed_tasks.desc())
                .limit(15)
                .all()
            )
            helper_rows = [
                {
                    "id": int(helper.id),
                    "name": (helper.full_name or helper.username
                             or helper.telegram_user_id or f"#{helper.id}"),
                    "completed": int(helper.completed_tasks or 0),
                    "rejected": int(helper.rejected_tasks or 0),
                    "status": helper.status or "",
                    "last_active_at": _iso(helper.last_active_at),
                }
                for helper in helpers
            ]
        total = len(tasks)
        completed = [row for row in tasks if row[0] == "completed"]
        spans = [
            (row[2] - row[1]).total_seconds() / 60.0
            for row in completed
            if row[1] is not None and row[2] is not None
        ]
        success_rate = (len(completed) / total * 100.0) if total else 0.0
        failed = sum(1 for row in tasks if row[0] in ("failed", "expired", "cancelled"))
        return {
            "days": days,
            "tasks_total": total,
            "tasks_completed": len(completed),
            "tasks_completed_window": int(recent_counts.get("completed", 0)),
            "tasks_abandoned": failed,
            "success_rate": round(success_rate, 1),
            "avg_minutes": round(sum(spans) / len(spans), 1) if spans else 0.0,
            "groups_completed": groups_completed,
            "bots_added_cells": verified_cells,
            "reports_open": int(reports.get("open", 0)),
            "reports_accepted": int(reports.get("accepted", 0)),
            "reports_dismissed": int(reports.get("dismissed", 0)),
            "helpers": helper_rows,
            "generated_at": now.isoformat(),
        }

    # ---------------------------------------------------------------- errors
    def errors_view(
        self, *, kind: str = "all", search: str = "", limit: int = 300
    ) -> dict[str, Any]:
        needle = search.strip().lower()
        limit = max(1, min(1000, int(limit)))
        rows: list[dict[str, Any]] = []
        with self.app.db.session() as session:
            groups = {
                int(row[0]): (row[1], row[2])
                for row in session.query(
                    CooperationGroup.id, CooperationGroup.title,
                    CooperationGroup.external_id,
                ).all()
            }
            bots = {
                int(row[0]): (row[1] or str(row[0]))
                for row in session.query(CooperationBot.id, CooperationBot.username).all()
            }
            if kind in ("all", "cell"):
                checks = (
                    session.query(MembershipCheck)
                    .filter(MembershipCheck.status != "verified")
                    .order_by(MembershipCheck.id.desc())
                    .limit(limit)
                    .all()
                )
                for check in checks:
                    title, external_id = groups.get(int(check.group_id or 0), ("", ""))
                    rows.append(
                        {
                            "type": "membership",
                            "type_fa": "بررسی عضویت",
                            "id": int(check.id),
                            "group_id": int(check.group_id or 0),
                            "bot_id": int(check.bot_id or 0),
                            "group": title or external_id or check.external_id or "—",
                            "bot": bots.get(int(check.bot_id or 0), "—"),
                            "status": check.status or "",
                            "status_fa": CELL_STATUSES_FA.get(
                                check.status or "", BOT_STATE_FA.get(
                                    check.status or "", check.status or ""
                                )
                            ),
                            "error_code": check.error_code or "",
                            "error": check.error_text or "",
                            "source": check.source or "",
                            "created_at": _iso(check.created_at),
                        }
                    )
            if kind in ("all", "group"):
                group_rows = (
                    session.query(CooperationGroup)
                    .filter(
                        CooperationGroup.deleted_at.is_(None),
                        CooperationGroup.last_error.isnot(None),
                        CooperationGroup.last_error != "",
                    )
                    .order_by(CooperationGroup.id.desc())
                    .limit(limit)
                    .all()
                )
                for group in group_rows:
                    rows.append(
                        {
                            "type": "group",
                            "type_fa": "خطای گروه",
                            "id": int(group.id),
                            "group_id": int(group.id),
                            "bot_id": 0,
                            "group": group.title or group.external_id,
                            "bot": "—",
                            "status": group.status or "",
                            "status_fa": GROUP_STATUS_FA.get(
                                group.status or "", group.status or ""
                            ),
                            "error_code": group.id_kind or "",
                            "error": group.last_error or "",
                            "source": "panel",
                            "created_at": _iso(group.last_checked_at or group.updated_at),
                        }
                    )
            if kind in ("all", "event"):
                events = (
                    session.query(MembershipEvent)
                    .order_by(MembershipEvent.id.desc())
                    .limit(limit)
                    .all()
                )
                for event in events:
                    title, external_id = groups.get(
                        int(event.group_id or 0), ("", "")
                    )
                    rows.append(
                        {
                            "type": "event",
                            "type_fa": "رویداد عضویت",
                            "id": int(event.id),
                            "group_id": int(event.group_id or 0),
                            "bot_id": int(event.bot_id or 0),
                            "group": title or external_id or "—",
                            "bot": bots.get(int(event.bot_id or 0), "—"),
                            "status": event.kind or "",
                            "status_fa": {
                                "bot_removed": "ربات حذف شد",
                                "flood_wait": "محدودیت نرخ",
                                "token_invalid": "توکن نامعتبر",
                            }.get(event.kind or "", event.kind or ""),
                            "error_code": event.kind or "",
                            "error": (event.detail_json or "")[:300],
                            "source": event.actor or "",
                            "created_at": _iso(event.created_at),
                        }
                    )
        if needle:
            rows = [
                row for row in rows
                if _like(row["group"], needle)
                or _like(row["bot"], needle)
                or _like(row["error"], needle)
                or _like(row["error_code"], needle)
            ]
        rows.sort(key=lambda row: row["created_at"], reverse=True)
        counts: dict[str, int] = {}
        for row in rows:
            counts[row["type"]] = counts.get(row["type"], 0) + 1
        return {
            "rows": rows[:limit],
            "total": len(rows),
            "counts": counts,
            "kind": kind,
        }

    # ------------------------------------------------------- phase 5 views
    def _smart_queue(self) -> SmartQueue:
        queue = getattr(self.app, "cooperation_queue", None)
        if queue is not None:
            return queue
        return SmartQueue(self._require_service(), self.app.db)

    def control_view(self) -> dict[str, Any]:
        """Configuration Center: every switch, its value and the queue state."""
        queue = self._smart_queue()
        service = self._require_service()
        return {
            "configuration": queue.configuration(),
            "summary": self.summary(),
            "emergency_stop": queue.stopped(),
            "auto_reassign": queue.auto_enabled(),
            "switches_available": [
                {"key": key, "kind": kind, "label_fa": label}
                for key, kind, label in SWITCHES
            ],
            "max_retry_wait": int(service.setting("retry_wait_max_seconds", 300) or 300),
        }

    def health_view(self) -> dict[str, Any]:
        """What the next health pass would do, from stored rows only."""
        service = self._require_service()
        with self.app.db.session() as session:
            narrowed = coop_scope.invite_only(service)
            ids = coop_scope.scoped_group_ids(session, narrowed)
            bots = (
                session.query(func.count(CooperationBot.id))
                .filter(
                    CooperationBot.account_id.isnot(None),
                    CooperationBot.token_state != "invalid",
                )
                .scalar()
                or 0
            )
            last = session.query(func.max(MembershipCheck.created_at)).scalar()
            checks = session.query(func.count(MembershipCheck.id)).scalar() or 0
        return {
            "scope_invite_only": narrowed,
            "groups": len(ids),
            "bots": int(bots),
            "planned_checks": len(ids) * int(bots),
            "budget_per_minute": int(service.setting("scan_budget_per_minute", 60) or 60),
            "interval_minutes": int(service.setting("health_interval_minutes", 60) or 60),
            "emergency_stop": service.emergency_stop_active(),
            "stored_checks": int(checks),
            "last_check_at": _iso(last),
        }

    def reputation_view(self, *, limit: int = 200) -> dict[str, Any]:
        from .cooperation.reputation import Reputation

        engine = getattr(self.app, "cooperation_reputation", None)
        if engine is None:
            engine = Reputation(self._require_service(), self.app.db)
        return {"summary": engine.summary(), "table": engine.table(limit=limit)}

    def audit_view(self, *, limit: int = 200) -> dict[str, Any]:
        return {"rows": coop_audit.rows(self.app.db, limit=limit)}

    def integration_view(self) -> dict[str, Any]:
        """Phase 6: the read-only link with customers, quotas and the stops."""
        from .cooperation.integration import CustomerIntegration

        engine = getattr(self.app, "cooperation_integration", None)
        if engine is None:
            engine = CustomerIntegration(self.app)
        return engine.snapshot()

    def recovery_view(self) -> dict[str, Any]:
        from .cooperation.watch import MembershipRecoveryEngine

        engine = getattr(self.app, "cooperation_recovery", None)
        if engine is None:
            engine = MembershipRecoveryEngine(self._require_service(), self.app.db)
        return engine.classify()

    # -------------------------------------------------------------- payload
    # ------------------------------------------------------------ schema state
    def schema_state(self) -> dict[str, Any]:
        """What the live database can answer, so no zero is invented.

        A database still at schema 31 has no ``bot_group_memberships`` and no
        ``coop_reports``. Every counter of this center would then read zero,
        which looks like "nothing is wrong". The panel says the data does not
        exist yet instead (the owner asked for exactly this).
        """
        version = 0
        tables: set[str] = set()
        try:
            with self.app.db.engine.connect() as conn:
                row = conn.execute(
                    text("SELECT MAX(version) FROM schema_migrations")
                ).fetchone()
                version = int((row[0] if row else 0) or 0)
                tables = {
                    str(name)
                    for (name,) in conn.execute(
                        text("SELECT name FROM sqlite_master WHERE type = 'table'")
                    ).fetchall()
                }
        except Exception:  # noqa: BLE001 - an unreadable schema is "not ready"
            return {
                "ready": False,
                "version": version,
                "missing": ["schema_migrations"],
                "message": "دادهٔ این بخش موجود نیست (دیتابیس خوانده نشد)",
            }
        required = (
            "coop_groups",
            "coop_bots",
            "coop_tasks",
            "coop_helpers",
            "bot_group_memberships",
            "membership_checks",
            "coop_reports",
        )
        missing = [name for name in required if name not in tables]
        ready = not missing
        return {
            "ready": ready,
            "version": version,
            "missing": missing,
            "message": "" if ready else f"دادهٔ این بخش موجود نیست (schema {version or 31})",
        }

    def payload(self, query: dict[str, list[str]]) -> dict[str, Any]:
        view = _first(query, "view", "summary") or "summary"
        if view not in VIEWS:
            raise ValueError(f"نمای نامعتبر: {view}")
        state = self.schema_state()
        if not state["ready"]:
            # No table, no number: the panel shows the reason, not a fake zero.
            return {
                "view": view,
                "available": False,
                "schema": state["version"],
                "missing": state["missing"],
                "message": state["message"],
            }
        if view == "summary":
            return {"view": view, "summary": self.summary()}
        if view == "bots":
            return {
                "view": view,
                **self.bots_view(
                    search=_first(query, "search"),
                    state=_first(query, "state", "all") or "all",
                ),
            }
        if view == "groups":
            return {
                "view": view,
                **self.groups_view(
                    search=_first(query, "search"),
                    status=_first(query, "status", "all") or "all",
                    only=_first(query, "only", "all") or "all",
                    scope_filter=_first(query, "scope", "all") or "all",
                ),
            }
        if view == "matrix":
            return {
                "view": view,
                **self.matrix_view(
                    search=_first(query, "search"),
                    only=_first(query, "only", "all") or "all",
                    scope_filter=_first(query, "scope", "all") or "all",
                ),
            }
        if view == "tasks":
            return {
                "view": view,
                **self.tasks_view(
                    status=_first(query, "status", "all") or "all",
                    search=_first(query, "search"),
                ),
            }
        if view == "helper":
            return {"view": view, **self.helper_view(int(_first(query, "helper_id", "0") or "0"))}
        if view == "control":
            return {"view": view, **self.control_view()}
        if view == "health":
            return {"view": view, **self.health_view()}
        if view == "reputation":
            return {"view": view, **self.reputation_view(
                limit=int(_first(query, "limit", "200") or "200")
            )}
        if view == "audit":
            return {"view": view, **self.audit_view(
                limit=int(_first(query, "limit", "200") or "200")
            )}
        if view == "recovery":
            return {"view": view, **self.recovery_view()}
        if view == "integration":
            return {"view": view, **self.integration_view()}
        if view == "analytics":
            days = _first(query, "days", "7") or "7"
            try:
                value = int(days)
            except ValueError:
                value = 7
            return {"view": view, **self.analytics_view(days=value)}
        return {
            "view": "errors",
            **self.errors_view(
                kind=_first(query, "kind", "all") or "all",
                search=_first(query, "search"),
                limit=int(_first(query, "limit", "300") or "300"),
            ),
        }

    # -------------------------------------------------------------- actions
    def action(
        self, name: str, data: dict[str, Any], *, actor: str = "manager"
    ) -> dict[str, Any]:
        """One owner action. A permission refusal is a normal answer."""
        allow = bool(data.get("allow_telegram"))
        service = self._require_service()
        if name == "bot-add":
            return self._bot_add(data, actor=actor, allow=allow)
        if name == "bot-label":
            return self._bot_label(data, actor=actor)
        if name == "bot-toggle":
            return self._bot_toggle(data, actor=actor)
        if name in {"bot-check", "bot-test"}:
            if not allow:
                return {
                    "action": name,
                    "ran": False,
                    "reason": NOT_ALLOWED_FA,
                    "detail": "برای بررسی توکن یا تست اتصال باید تیک اجازهٔ تماس "
                              "واقعی با تلگرام را بزنی.",
                }
            return self._bot_health(data, actor=actor)
        if name == "group-update":
            return self._group_update(data, actor=actor)
        if name == "group-toggle":
            return service.set_group_enabled(
                int(data["group_id"]), bool(data.get("enabled")), actor=actor
            )
        if name == "group-recheck":
            if not allow:
                return {"action": name, "ran": False, "reason": NOT_ALLOWED_FA}
            return {
                "action": name,
                "ran": True,
                "result": service.scan_group(int(data["group_id"]), source="dashboard"),
            }
        if name == "task-release":
            return service.owner_release_task(
                int(data["task_id"]), note=str(data.get("note") or ""), actor=actor
            )
        if name == "task-reassign":
            return service.owner_reassign(
                int(data["task_id"]), int(data["helper_id"]), actor=actor
            )
        if name == "task-approve":
            return service.owner_approve(int(data["task_id"]), actor=actor)
        if name == "task-reject":
            return service.owner_reject(
                int(data["task_id"]), note=str(data.get("note") or ""), actor=actor
            )
        if name == "report-decide":
            return service.decide_report(
                int(data["report_id"]),
                str(data["decision"]),
                note=str(data.get("note") or ""),
                actor=actor,
            )
        if name == "group-add":
            # New group path: parse the pasted lines, store rows, no Telegram call.
            text = str(data.get("text") or "")
            if not text.strip():
                raise ValueError("متنی برای افزودن فرستاده نشد")
            importer = getattr(self.app, "import_cooperation_groups", None)
            if importer is None:
                raise ValueError("مسیر افزودن گروه در این نسخه نیست")
            result = importer(text, actor=actor)
            return {"action": name, "ran": True, **result}
        # ------------------------------------------------ phase 5 actions
        if name == "health-scan":
            from .cooperation.watch import MembershipHealthChecker

            checker = getattr(self.app, "cooperation_health_checker", None)
            if checker is None:
                checker = MembershipHealthChecker(service, service.matrix)
            dry = bool(data.get("dry_run"))
            try:
                max_wait = int(service.setting("retry_wait_max_seconds", 300) or 300)
            except (TypeError, ValueError):
                max_wait = 300
            return {
                "action": name,
                "dry_run": dry,
                "result": checker.run(dry_run=dry, max_retry_wait=max_wait),
            }
        if name == "reconcile":
            from .cooperation.watch import MembershipReconciler

            engine = getattr(self.app, "cooperation_reconciler", None)
            if engine is None:
                engine = MembershipReconciler(service, self.app.db)
            dry = bool(data.get("dry_run"))
            return {"action": name, **engine.reconcile(dry_run=dry, actor=actor)}
        if name == "recovery-apply":
            from .cooperation.watch import MembershipRecoveryEngine

            engine = getattr(self.app, "cooperation_recovery", None)
            if engine is None:
                engine = MembershipRecoveryEngine(service, self.app.db)
            dry = bool(data.get("dry_run"))
            return {"action": name, **engine.apply(dry_run=dry, actor=actor)}
        if name == "assign-group":
            return {
                "action": name,
                **self._smart_queue().assign_group(
                    int(data["group_id"]), force=True,
                    dry_run=bool(data.get("dry_run")), actor=actor,
                ),
            }
        if name == "assign-due":
            try:
                limit = int(data.get("limit") or 5)
            except (TypeError, ValueError):
                limit = 5
            return {
                "action": name,
                **self._smart_queue().assign_due(
                    limit=limit, dry_run=bool(data.get("dry_run"))
                ),
            }
        if name == "switch":
            return {
                "action": name,
                **self._smart_queue().set_switch(
                    str(data.get("key") or ""), data.get("value"), actor=actor
                ),
            }
        if name == "emergency-stop":
            return {
                "action": name,
                **self._smart_queue().set_emergency_stop(
                    bool(data.get("on")), actor=actor
                ),
            }
        raise ValueError(f"عملیات نامعتبر: {name}")

    # ---------------------------------------------------------- write helpers
    def _bot_add(self, data: dict[str, Any], *, actor: str, allow: bool) -> dict:
        name = str(data.get("name") or "").strip()
        token = str(data.get("token") or "").strip()
        if not token:
            raise ValueError("توکن ربات لازم است")
        if allow:
            result = self.app.bots.add(name, token, actor=actor)
        else:
            # No network: the token is stored encrypted and unverified, exactly
            # as an offline add would. Nothing here ever echoes the token.
            result = self.app.bots.add(
                name, token, actor=actor,
                verification={"ok": False, "username": "", "error": NOT_ALLOWED_FA},
            )
        synced = self._require_service().sync_bots()
        return {
            "action": "bot-add",
            "ran": bool(allow),
            "reason": "" if allow else NOT_ALLOWED_FA,
            "bot": {
                "account_id": result.get("id"),
                "label": result.get("label"),
                "username": result.get("username") or "",
                "verified": bool(result.get("verified")),
                "enabled": bool(allow and result.get("verified")),
                "error": str(result.get("error") or "")[:200],
            },
            "sync": synced,
        }

    def _bot_label(self, data: dict[str, Any], *, actor: str) -> dict:
        account_id = int(data["account_id"])
        result = self.app.bots.set_label(
            account_id, str(data.get("label") or ""), actor=actor
        )
        self._require_service().sync_bots()
        return {"action": "bot-label", "ran": True, **result}

    def _bot_toggle(self, data: dict[str, Any], *, actor: str) -> dict:
        service = self._require_service()
        bot_id = int(data["bot_id"])
        active = bool(data.get("active"))
        service.set_bot_active(bot_id, active, actor=actor)
        with self.app.db.session() as session:
            bot = session.get(CooperationBot, bot_id)
            account_id = int(bot.account_id) if bot and bot.account_id else None
        note = ""
        if account_id:
            accounts = {
                int(row["id"]): row for row in self.app.bots.list_bots()
            }
            info = accounts.get(account_id) or {}
            if not active:
                self.app.bots.toggle(account_id, False, actor=actor)
            elif str(info.get("status") or "") == "active":
                self.app.bots.toggle(account_id, True, actor=actor)
            else:
                note = "حساب این ربات تأیید نشده است؛ تا بررسی سلامت توکن، ارسال نمی‌کند."
        return {
            "action": "bot-toggle", "ran": True, "bot_id": bot_id,
            "active": active, "note": note,
        }

    def _bot_health(self, data: dict[str, Any], *, actor: str) -> dict:
        """Real ``getMe``; the outcome is stored on the coop bot row."""
        bot_id = int(data["bot_id"])
        with self.app.db.session() as session:
            bot = session.get(CooperationBot, bot_id)
            if bot is None:
                raise ValueError("ربات پیدا نشد")
            account_id = int(bot.account_id) if bot.account_id else 0
        if not account_id:
            raise ValueError("این ربات به هیچ حساب رباتی وصل نیست")
        result = self.app.bots.verify(account_id, actor=actor)
        now = utcnow()
        with self.app.db.session() as session:
            bot = session.get(CooperationBot, bot_id)
            if bot is not None:
                bot.last_checked_at = now
                bot.token_state = "ok" if result.get("ok") else "invalid"
                bot.last_error = "" if result.get("ok") else str(result.get("error") or "")[:300]
                bot.last_error_code = "" if result.get("ok") else "getMe"
                if result.get("username"):
                    bot.username = str(result["username"])[:256]
        return {
            "action": "bot-check",
            "ran": True,
            "ok": bool(result.get("ok")),
            "username": result.get("username") or "",
            "error": result.get("error") or "",
        }

    def _group_update(self, data: dict[str, Any], *, actor: str) -> dict:
        service = self._require_service()
        payload: dict[str, Any] = {"actor": actor}
        if "title" in data:
            payload["title"] = str(data.get("title") or "")
        if "invite_link" in data:
            payload["invite_link"] = str(data.get("invite_link") or "")
        if len(payload) == 1:
            raise ValueError("هیچ فیلدی برای ویرایش فرستاده نشد")
        row = service.update_group(int(data["group_id"]), **payload)
        return {"action": "group-update", "ran": True, "group": row}


def membership_payload(app, query: dict[str, list[str]]) -> dict[str, Any]:
    return MembershipCommandCenter(app).payload(query)


def _audit_dashboard_action(
    app, name: str, actor: str, *, ran: bool, detail: dict[str, Any]
) -> None:
    """Every dashboard button leaves one row behind, taken or refused."""
    try:
        coop_audit.record(
            app.db,
            actor=actor,
            action=f"dashboard:{name}",
            entity_type="console",
            detail={"ran": ran, **detail},
        )
    except Exception:  # noqa: BLE001 - history must never break the action
        pass


def membership_action(
    app, action: str, data: dict[str, Any], *, actor: str = "manager"
) -> dict[str, Any]:
    """Run one dashboard action and keep a trace of it.

    The panel has no button without a backend, and no backend call without a
    record: the audit row says which action ran, on which row, and why it was
    refused when the owner had not allowed a Telegram call.
    """
    name = action.removeprefix("membership-")
    center = MembershipCommandCenter(app)
    try:
        result = center.action(name, data, actor=actor)
    except Exception as exc:  # noqa: BLE001 - recorded, then raised as before
        _audit_dashboard_action(
            app, name, actor, ran=False, detail={"error": type(exc).__name__}
        )
        raise
    if isinstance(result, dict):
        ran = bool(result.get("ran", True)) and not result.get("reason")
        detail = {
            key: result.get(key)
            for key in ("group_id", "task_id", "bot_id", "report_id", "reason")
            if result.get(key) is not None
        }
    else:
        ran, detail = True, {}
    _audit_dashboard_action(app, name, actor, ran=ran, detail=detail)
    return result
