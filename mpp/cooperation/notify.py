"""Queued notices for volunteers and the owner (phase 2.5).

Why a queue and not a direct send: a volunteer's tap must never wait for a
network call, and the owner's notices must come from the maintenance loop, not
from the request path. So every notice is written as a row first
(``coop_notifications``) and a single ``flush`` — called from
``App._maintenance_loop`` — delivers it.

Two guarantees:

* **No duplicate message.** ``dedupe_key`` is unique in the table. A repeated
  event, or a worker that runs twice, cannot send the same notice twice.
* **Switchable.** ``coop.notify_enabled`` turns volunteer notices off and
  ``coop.notify_admin`` turns owner notices off. A notice queued while a switch
  is off is marked ``skipped``; turning the switch back on never replays it.

The owner notices are not hooked into every code path. :meth:`sweep` reads the
database once per maintenance tick and queues what the owner must see: an open
volunteer report, a dead bot token, a mission stuck in review, a bot that left a
group. Each item carries a key of its own, so the sweep can run every minute.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any, Callable

from sqlalchemy.exc import IntegrityError

from ..database.clock import utcnow
from .models import (
    CooperationBot,
    CooperationGroup,
    CooperationHelper,
    CooperationNotification,
    CooperationReport,
    CooperationTask,
    MembershipEvent,
)
from .texts import REPORT_REASON_LABELS_FA

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
# A mission left in "needs review" longer than this is worth an owner notice.
STUCK_AFTER = timedelta(hours=1)
# Owner notices read this much back; the dedupe key keeps a re-read harmless.
DROP_LOOKBACK_DAYS = 2


class CooperationNotifier:
    """Write notices now, deliver them from the maintenance loop."""

    def __init__(self, service, db, *, sender=None, clock=None) -> None:
        self.service = service
        self.db = db
        # ``sender(text, telegram_user_id)`` — an empty id means "the owner".
        self.sender: Callable[[str, str], bool] | None = sender
        self.clock = clock or utcnow

    def _now(self) -> datetime:
        return self.clock()

    def _setting(self, key: str, default: Any) -> Any:
        try:
            return self.service.setting(key, default)
        except Exception:  # noqa: BLE001 - a broken setting must not stop work
            log.debug("cooperation notify: setting %s unreadable", key, exc_info=True)
            return default

    def enabled(self, recipient_type: str) -> bool:
        if str(recipient_type) == "admin":
            return bool(self._setting("notify_admin", True))
        return bool(self._setting("notify_enabled", True))

    # ------------------------------------------------------------------ queue
    def queue(
        self,
        *,
        recipient_type: str,
        telegram_user_id: str = "",
        kind: str,
        dedupe_key: str,
        text: str,
        group_id: int | None = None,
        task_id: int | None = None,
    ) -> bool:
        """Store one notice. ``False`` means it was already stored once."""
        key = str(dedupe_key or "").strip()[:160]
        if not key or not str(text or "").strip():
            return False
        with self.db.session() as session:
            row = CooperationNotification(
                recipient_type=str(recipient_type)[:16],
                telegram_user_id=str(telegram_user_id or "").strip()[:64],
                kind=str(kind)[:32],
                dedupe_key=key,
                group_id=int(group_id) if group_id else None,
                task_id=int(task_id) if task_id else None,
                text=str(text)[:3900],
                status="pending",
                created_at=self._now(),
            )
            session.add(row)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                return False
        return True

    def queue_helper(self, helper_id: int | None, *, kind: str, dedupe_key: str,
                     text: str, task_id: int | None = None,
                     group_id: int | None = None) -> bool:
        """One notice for one volunteer, addressed by ``coop_helpers`` id."""
        if not helper_id:
            return False
        with self.db.session() as session:
            helper = session.get(CooperationHelper, int(helper_id))
            user_id = helper.telegram_user_id if helper is not None else ""
        if not user_id:
            return False
        return self.queue(
            recipient_type="helper", telegram_user_id=user_id, kind=kind,
            dedupe_key=dedupe_key, text=text, task_id=task_id, group_id=group_id,
        )

    def queue_admin(self, *, kind: str, dedupe_key: str, text: str,
                    group_id: int | None = None, task_id: int | None = None) -> bool:
        return self.queue(
            recipient_type="admin", kind=kind, dedupe_key=dedupe_key,
            text=text, group_id=group_id, task_id=task_id,
        )

    # ------------------------------------------------------------------ sweep
    def sweep(self) -> dict[str, int]:
        """Queue the owner notices the database already proves. Never raises."""
        queued = {"reports": 0, "tokens": 0, "stuck": 0, "drops": 0}
        if not self.enabled("admin"):
            return queued
        try:
            queued["reports"] = self._sweep_reports()
            queued["tokens"] = self._sweep_tokens()
            queued["stuck"] = self._sweep_stuck()
            queued["drops"] = self._sweep_drops()
        except Exception:  # noqa: BLE001 - the maintenance loop must keep going
            log.exception("cooperation notify: owner sweep failed")
        return queued

    def _sweep_reports(self) -> int:
        count = 0
        with self.db.session() as session:
            rows = (
                session.query(CooperationReport)
                .filter(CooperationReport.status == "open")
                .order_by(CooperationReport.id.asc())
                .limit(50)
                .all()
            )
            for report in rows:
                group = session.get(CooperationGroup, int(report.group_id or 0))
                title = (group.title or group.external_id) if group else "گروه نامشخص"
                label = REPORT_REASON_LABELS_FA.get(report.reason, report.reason)
                note = f"\nیادداشت همکار: {report.note}" if report.note else ""
                text = (
                    f"🚩 گزارش همکار روی «{title}»\n"
                    f"دلیل: {label}{note}\n"
                    f"مأموریت #{report.task_id or '—'} بسته شد و گروه در وضعیت "
                    f"«نیازمند بررسی» است.\nگزارش #{int(report.id)}"
                )
                if self.queue_admin(
                    kind="report_open", dedupe_key=f"report:{int(report.id)}",
                    text=text, group_id=report.group_id, task_id=report.task_id,
                ):
                    count += 1
        return count

    def _sweep_tokens(self) -> int:
        count = 0
        day = self._now().strftime("%Y-%m-%d")
        with self.db.session() as session:
            rows = (
                session.query(CooperationBot)
                .filter(
                    CooperationBot.token_state == "invalid",
                    CooperationBot.active.is_(True),
                )
                .order_by(CooperationBot.id)
                .all()
            )
            for bot in rows:
                name = f"@{bot.username}" if bot.username else f"ربات #{bot.id}"
                text = (
                    f"⛔ توکن {name} نامعتبر است؛ بررسی عضویت با آن متوقف شد. "
                    "توکن را در پنل ربات‌ها به‌روز کن."
                )
                if self.queue_admin(
                    kind="token_invalid",
                    dedupe_key=f"token:{int(bot.id)}:{day}",
                    text=text,
                ):
                    count += 1
        return count

    def _sweep_stuck(self) -> int:
        count = 0
        cutoff = self._now() - STUCK_AFTER
        with self.db.session() as session:
            rows = (
                session.query(CooperationTask)
                .filter(
                    CooperationTask.status == "needs_review",
                    CooperationTask.assigned_at.isnot(None),
                    CooperationTask.assigned_at <= cutoff,
                )
                .order_by(CooperationTask.id.asc())
                .limit(50)
                .all()
            )
            for task in rows:
                group = session.get(CooperationGroup, int(task.group_id))
                title = (group.title or group.external_id) if group else "گروه نامشخص"
                text = (
                    f"⏳ مأموریت #{int(task.id)} برای «{title}» بیش از یک ساعت "
                    "در وضعیت «نیازمند بررسی» مانده است."
                )
                if self.queue_admin(
                    kind="stuck_task", dedupe_key=f"stuck:{int(task.id)}",
                    text=text, group_id=task.group_id, task_id=task.id,
                ):
                    count += 1
        return count

    def _sweep_drops(self) -> int:
        count = 0
        since = self._now() - timedelta(days=DROP_LOOKBACK_DAYS)
        with self.db.session() as session:
            rows = (
                session.query(MembershipEvent)
                .filter(
                    MembershipEvent.kind == "bot_removed",
                    MembershipEvent.created_at >= since,
                )
                .order_by(MembershipEvent.id.asc())
                .limit(50)
                .all()
            )
            for event in rows:
                group = session.get(CooperationGroup, int(event.group_id or 0))
                bot = session.get(CooperationBot, int(event.bot_id or 0))
                title = (group.title or group.external_id) if group else "گروه نامشخص"
                name = f"@{bot.username}" if bot and bot.username else "ربات"
                text = (
                    f"⚠️ {name} از گروه «{title}» حذف شد. گروه دوباره «ناقص» "
                    "شده و مأموریت تازه ساخته می‌شود."
                )
                if self.queue_admin(
                    kind="membership_drop", dedupe_key=f"drop:{int(event.id)}",
                    text=text, group_id=event.group_id,
                ):
                    count += 1
        return count

    # ------------------------------------------------------------------ flush
    def flush(self, *, limit: int = 20) -> dict[str, int]:
        """Deliver pending notices. Runs in a worker thread (network calls)."""
        result = {"sent": 0, "failed": 0, "skipped": 0, "left": 0}
        with self.db.session() as session:
            rows = (
                session.query(CooperationNotification)
                .filter(CooperationNotification.status == "pending")
                .order_by(CooperationNotification.id.asc())
                .limit(max(1, int(limit)))
                .all()
            )
            pending = [
                {
                    "id": int(row.id),
                    "recipient_type": row.recipient_type,
                    "telegram_user_id": row.telegram_user_id or "",
                    "text": row.text or "",
                    "attempts": int(row.attempts or 0),
                }
                for row in rows
            ]
        for item in pending:
            if not self.enabled(item["recipient_type"]):
                self._settle(item["id"], "skipped")
                result["skipped"] += 1
                continue
            if self.sender is None:
                result["left"] += 1
                continue
            try:
                delivered = bool(self.sender(item["text"], item["telegram_user_id"]))
            except Exception:  # noqa: BLE001 - one bad notice never stops the rest
                log.warning("cooperation notify: sender raised", exc_info=True)
                delivered = False
            if delivered:
                self._settle(item["id"], "sent")
                result["sent"] += 1
            else:
                attempts = item["attempts"] + 1
                self._settle(
                    item["id"], "failed" if attempts >= MAX_ATTEMPTS else "pending",
                    attempts=attempts,
                )
                result["failed"] += 1 if attempts >= MAX_ATTEMPTS else 0
                result["left"] += 1
        return result

    def _settle(self, notification_id: int, status: str,
                *, attempts: int | None = None) -> None:
        with self.db.session() as session:
            row = session.get(CooperationNotification, int(notification_id))
            if row is None:
                return
            row.status = status
            if status == "sent":
                row.sent_at = self._now()
            if attempts is not None:
                row.attempts = int(attempts)
            session.commit()

    def tick(self, *, limit: int = 20) -> dict[str, Any]:
        """One maintenance pass: queue owner notices, then deliver everything."""
        queued = self.sweep()
        delivered = self.flush(limit=limit)
        return {"queued": queued, "delivered": delivered}

    # ------------------------------------------------------------------ reads
    def pending(self) -> int:
        with self.db.session() as session:
            return int(
                session.query(CooperationNotification)
                .filter(CooperationNotification.status == "pending")
                .count()
            )

    def rows(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = (
                session.query(CooperationNotification)
                .order_by(CooperationNotification.id.desc())
                .limit(int(limit))
                .all()
            )
            return [
                {
                    "id": int(row.id),
                    "recipient_type": row.recipient_type,
                    "telegram_user_id": row.telegram_user_id or "",
                    "kind": row.kind,
                    "status": row.status,
                    "attempts": int(row.attempts or 0),
                    "text": row.text or "",
                    "created_at": row.created_at,
                    "sent_at": row.sent_at,
                }
                for row in rows
            ]


def describe_payload(payload: dict[str, Any]) -> str:
    """Small helper for logs/tests: the payload as compact JSON."""
    return json.dumps(payload, ensure_ascii=False, default=str)
