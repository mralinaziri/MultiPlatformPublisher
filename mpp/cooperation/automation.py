"""Smart queue and owner switches (phase 5).

What the queue already guaranteed before this file (and still does):

* one open mission per group — the partial unique index in SQLite;
* expiry and automatic release — ``CooperationService.release_expired``;
* no hoarding — ``max_open_tasks_per_helper`` and ``max_daily_tasks``;
* tunable priority — the ``w_*`` weights.

What this file adds:

* **automatic assignment** — the least loaded volunteer who still has room,
  with a real lock on the group (a conditional ``UPDATE``), so two workers can
  never hand the same group out twice. Off by default; one switch turns it on.
* **emergency stop** — blocks new assignment and the periodic scan. It never
  cancels, releases or rewrites an existing mission: the stored state stays.
* **dry run** — the same decision, printed, with no write.
* **configuration center state** — one place that lists every switch, its type
  and its current value, so the panel has no table of its own.
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Any

from sqlalchemy.exc import IntegrityError

from ..database.clock import utcnow
from . import audit as coop_audit
from . import scope as coop_scope
from .distribution import DEFAULT_WEIGHTS, HelperSlot, helper_allowed
from .models import (
    OPEN_TASK_STATUSES,
    CooperationGroup,
    CooperationHelper,
    CooperationTask,
)

log = logging.getLogger(__name__)

# The switches the Configuration Center shows: key, type, label.
SWITCHES: tuple[tuple[str, str, str], ...] = (
    ("emergency_stop", "bool", "توقف فوری تخصیص و اسکن"),
    ("auto_reassign", "bool", "تخصیص خودکار به کم‌بارترین همکار"),
    ("domain_invite_only", "bool", "فقط گروه‌های دارای لینک دعوت"),
    ("notify_enabled", "bool", "اعلان به همکاران"),
    ("notify_admin", "bool", "اعلان به مدیر"),
    ("health_interval_minutes", "int", "فاصلهٔ بررسی سلامت (دقیقه)"),
    ("check_interval_hours", "int", "فاصلهٔ بررسی هر گروه (ساعت)"),
    ("health_batch_groups", "int", "تعداد گروه در هر پاس بررسی سلامت"),
    ("scan_budget_per_minute", "int", "سقف فراخوانی Bot API در دقیقه"),
    ("bots_per_task", "int", "تعداد ربات در هر مأموریت"),
    ("task_timeout_minutes", "int", "مهلت مأموریت (دقیقه)"),
    ("max_open_tasks_per_helper", "int", "سقف مأموریت باز هر همکار"),
    ("max_daily_tasks", "int", "سقف مأموریت روزانه هر همکار"),
    ("retry_wait_max_seconds", "int", "بیشترین صبر در Flood Wait (ثانیه)"),
    # Priority weights: the owner tunes the score, no code change needed.
    ("w_missing_bots", "float", "وزن ربات‌های غایب"),
    ("w_priority", "float", "وزن اولویت گروه"),
    ("w_difficulty", "float", "وزن سختی گروه"),
    ("w_staleness", "float", "وزن کهنگی بررسی"),
    ("w_wait", "float", "وزن انتظار در صف"),
    ("w_reports", "float", "وزن گزارش‌های باز (معمولاً منفی)"),
    ("w_helper_history", "float", "وزن سابقهٔ همکار"),
)


class SmartQueue:
    """Assignment decisions, with a lock, a switch and a dry run."""

    def __init__(self, service, db, *, clock=None) -> None:
        self.service = service
        self.db = db
        self.clock = clock or utcnow

    def _now(self):
        return self.clock()

    # ------------------------------------------------------------- switches
    def stopped(self) -> bool:
        return bool(self.service.setting("emergency_stop", False))

    def auto_enabled(self) -> bool:
        return bool(self.service.setting("auto_reassign", False))

    def configuration(self) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        for key, kind, label in SWITCHES:
            value = self.service.setting(key, DEFAULT_WEIGHTS.get(key))
            if kind == "bool":
                value = bool(value)
            elif kind == "float":
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    value = float(DEFAULT_WEIGHTS.get(key, 0.0))
            else:
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    value = 0
            rows.append({"key": key, "kind": kind, "label_fa": label, "value": value})
        return {
            "switches": rows,
            "emergency_stop": self.stopped(),
            "auto_reassign": self.auto_enabled(),
            "scope": coop_scope.scope_state(self.service),
        }

    def set_switch(self, key: str, value: Any, *, actor: str = "manager") -> dict[str, Any]:
        allowed = {name for name, _kind, _label in SWITCHES}
        if key not in allowed:
            raise ValueError(f"کلید ناشناخته: {key}")
        kind = next(item[1] for item in SWITCHES if item[0] == key)
        if kind == "bool":
            parsed: Any = bool(value)
        elif kind == "float":
            # A weight may be negative; ``w_reports`` is -25 by default.
            try:
                parsed = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("مقدار عددی لازم است") from exc
            if parsed != parsed or abs(parsed) > 1000:  # NaN or absurd weight
                raise ValueError("وزن باید عددی متعارف باشد")
        else:
            try:
                parsed = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("مقدار عددی لازم است") from exc
            if parsed < 0:
                raise ValueError("مقدار منفی مجاز نیست")
        saved = self.service.set_setting(key, parsed, actor=actor)
        coop_audit.record(
            self.db, actor=actor, action="switch_changed", entity_type="setting",
            detail={"key": key, "value": parsed},
            now=self._now(),
        )
        if key == "emergency_stop":
            self._announce(parsed, actor=actor)
        return {"key": key, "value": saved}

    def set_emergency_stop(self, on: bool, *, actor: str = "manager") -> dict[str, Any]:
        return self.set_switch("emergency_stop", bool(on), actor=actor)

    def _announce(self, on: bool, *, actor: str) -> None:
        notifier = getattr(self.service, "notifier", None)
        if notifier is None:
            return
        notifier.queue_admin(
            kind="emergency_stop",
            dedupe_key=f"stop:{'on' if on else 'off'}:{self._now().strftime('%Y%m%d%H')}",
            text=(
                "⛔ توقف فوری روشن شد: تخصیص و اسکن جدید متوقف است. وضعیت موجود حفظ "
                "می‌شود."
                if on
                else "✅ توقف فوری خاموش شد: تخصیص و اسکن ادامه می‌یابد."
            ),
        )

    # -------------------------------------------------------------- decisions
    def _candidates(self, session) -> list[dict[str, Any]]:
        """Active volunteers, least loaded first, with their fairness caps."""
        max_open = int(self.service.setting("max_open_tasks_per_helper", 2) or 0)
        max_daily = int(self.service.setting("max_daily_tasks", 10) or 0)
        rows = session.query(CooperationHelper).filter(
            CooperationHelper.status == "active"
        ).order_by(CooperationHelper.id).all()
        out: list[dict[str, Any]] = []
        for helper in rows:
            open_tasks = (
                session.query(CooperationTask)
                .filter(
                    CooperationTask.helper_id == int(helper.id),
                    CooperationTask.status.in_(OPEN_TASK_STATUSES),
                )
                .count()
            )
            slot = HelperSlot(
                helper_id=int(helper.id),
                open_tasks=int(open_tasks),
                completed_today=0,
                completed_total=int(helper.completed_tasks or 0),
                status=helper.status or "active",
            )
            allowed, _reason = helper_allowed(slot, max_open=max_open, max_daily=max_daily)
            if not allowed:
                continue
            out.append(
                {
                    "helper_id": int(helper.id),
                    "name": helper.full_name or helper.username
                    or helper.telegram_user_id or f"#{helper.id}",
                    "open_tasks": int(open_tasks),
                    "completed": int(helper.completed_tasks or 0),
                }
            )
        out.sort(key=lambda row: (row["open_tasks"], -row["completed"], row["helper_id"]))
        return out

    def plan(self, group_id: int) -> dict[str, Any]:
        """What auto assignment would do for one group, without writing."""
        with self.db.session() as session:
            group = session.get(CooperationGroup, int(group_id))
            if group is None or group.deleted_at is not None:
                raise ValueError("گروه پیدا نشد")
            if not coop_scope.in_scope(group, coop_scope.invite_only(self.service)):
                return {"group_id": int(group_id), "state": "out_of_scope"}
            candidates = self._candidates(session)
            bots = self.service._missing_bots(session, int(group.id))  # noqa: SLF001
            open_tasks = (
                session.query(CooperationTask)
                .filter(
                    CooperationTask.group_id == int(group.id),
                    CooperationTask.status.in_(OPEN_TASK_STATUSES),
                )
                .count()
            )
        if not bots:
            return {"group_id": int(group_id), "state": "complete"}
        if open_tasks:
            return {"group_id": int(group_id), "state": "already_assigned"}
        if not candidates:
            return {"group_id": int(group_id), "state": "no_helper"}
        per_task = int(self.service.setting("bots_per_task", 2) or 1)
        chosen = candidates[0]
        return {
            "group_id": int(group_id),
            "state": "plan",
            "helper": chosen,
            "candidates": len(candidates),
            "bots": [bot["username"] or str(bot["id"]) for bot in bots[:per_task]],
            "bots_missing": len(bots),
        }

    def assign_group(
        self, group_id: int, *, force: bool = False, dry_run: bool = False,
        actor: str = "auto",
    ) -> dict[str, Any]:
        """Give one group to the least loaded volunteer, under a real lock.

        ``force`` is the owner's manual "reassign" action, which works even when
        the automatic switch is off. The emergency stop always wins.
        """
        if self.stopped():
            return {"state": "stopped", "group_id": int(group_id)}
        if not force and not self.auto_enabled():
            return {"state": "auto_off", "group_id": int(group_id)}
        plan = self.plan(group_id)
        if plan.get("state") != "plan":
            return plan
        if dry_run:
            return {**plan, "dry_run": True}
        helper = plan["helper"]
        now = self._now()
        with self.db.session() as session:
            # The lock: only the worker that finds the group unassigned wins.
            claimed = (
                session.query(CooperationGroup)
                .filter(
                    CooperationGroup.id == int(group_id),
                    CooperationGroup.assigned_helper_id.is_(None),
                )
                .update(
                    {
                        CooperationGroup.assigned_helper_id: helper["helper_id"],
                        CooperationGroup.assigned_at: now,
                    },
                    synchronize_session=False,
                )
            )
            if not claimed:
                session.rollback()
                return {"state": "locked", "group_id": int(group_id)}
            group = session.get(CooperationGroup, int(group_id))
            bots = self.service._missing_bots(session, int(group_id))  # noqa: SLF001
            per_task = int(self.service.setting("bots_per_task", 2) or 1)
            timeout = int(self.service.setting("task_timeout_minutes", 60) or 60)
            expires_at = now + timedelta(minutes=timeout)
            task = CooperationTask(
                group_id=int(group_id),
                helper_id=int(helper["helper_id"]),
                bot_ids_json=json.dumps([int(bot["id"]) for bot in bots[:per_task]]),
                status="assigned",
                assigned_at=now,
                deadline_at=expires_at,
                expires_at=expires_at,
            )
            session.add(task)
            try:
                session.flush()
            except IntegrityError:
                session.rollback()
                return {"state": "conflict", "group_id": int(group_id)}
            if group is not None:
                group.status = "assigned"
                group.assigned_helper_id = int(helper["helper_id"])
                group.assigned_at = now
                group.last_error = None
            task_id = int(task.id)
            session.commit()
        coop_audit.record(
            self.db, actor=actor, action="auto_assigned", entity_type="task",
            entity_id=task_id, group_id=int(group_id), task_id=task_id,
            helper_id=int(helper["helper_id"]),
            detail={"open_before": helper["open_tasks"]},
            now=now,
        )
        return {
            "state": "assigned",
            "group_id": int(group_id),
            "task_id": task_id,
            "helper_id": int(helper["helper_id"]),
            "helper": helper["name"],
        }

    def assign_due(self, *, limit: int = 5, dry_run: bool = False) -> dict[str, Any]:
        """Automatic pass over free groups. Off unless the switch is on."""
        if self.stopped():
            return {"state": "stopped", "assigned": 0}
        if not self.auto_enabled():
            return {"state": "auto_off", "assigned": 0}
        with self.db.session() as session:
            ids = coop_scope.scoped_group_ids(session, coop_scope.invite_only(self.service))
            groups = (
                session.query(CooperationGroup.id)
                .filter(CooperationGroup.id.in_(ids or [0]))
                .filter(CooperationGroup.status == "waiting")
                .filter(CooperationGroup.assigned_helper_id.is_(None))
                .order_by(CooperationGroup.priority.desc(), CooperationGroup.id)
                .limit(max(1, int(limit)))
                .all()
            )
            candidates = [int(row[0]) for row in groups]
        done: list[dict[str, Any]] = []
        for group_id in candidates:
            outcome = self.assign_group(group_id, dry_run=dry_run, actor="auto")
            if outcome.get("state") == "assigned":
                done.append(outcome)
        return {
            "state": "planned" if dry_run else "done",
            "candidates": len(candidates),
            "assigned": len(done),
            "rows": done,
        }
