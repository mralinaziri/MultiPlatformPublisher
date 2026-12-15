"""Collaborator reputation (phase 5).

The score comes from verified results only. A volunteer's click, a report they
file, or a mission they ask for adds nothing. Only an owner approval or a Bot
API verdict that closed the mission counts as done.

Positive and negative items (owner's section 8):

* done mission, verified by the owner or the API             +10
* rejected mission (owner said no, or the scan found it undone)  -5
* a claim the owner dismissed as wrong                          -8
* a mission the volunteer dropped after it was handed out        -1

Levels: 1 (0–19), 2 (20–49), 3 (50–99), 4 (100–199), 5 (200+).

Anti-cheat: a dismissed report counts against the volunteer; a repeated report
for the same mission is refused by the database (unique key in ``coop_reports``);
a mission that the scan proved incomplete never becomes a positive item.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func

from ..database.clock import utcnow
from .models import (
    CooperationHelper,
    CooperationReport,
    CooperationTask,
    OPEN_TASK_STATUSES,
)

LEVELS: tuple[tuple[int, int], ...] = (
    (0, 1), (20, 2), (50, 3), (100, 4), (200, 5),
)
LEVEL_FA: dict[int, str] = {
    1: "تازه‌کار",
    2: "فعال",
    3: "قابل‌اعتماد",
    4: "حرفه‌ای",
    5: "سرگروه",
}
POINTS = {"completed": 10, "rejected": -5, "dismissed_report": -8, "abandoned": -1}
# More than this share of dismissed claims marks the volunteer for a look.
FALSE_CLAIM_LIMIT = 0.3


def level_for(score: int) -> int:
    level = 1
    for threshold, value in LEVELS:
        if score >= threshold:
            level = value
    return level


def score_of(*, completed: int, rejected: int, dismissed: int, abandoned: int) -> int:
    return max(
        0,
        completed * POINTS["completed"]
        + rejected * POINTS["rejected"]
        + dismissed * POINTS["dismissed_report"]
        + abandoned * POINTS["abandoned"],
    )


class Reputation:
    """Read-only scoring over stored rows; nothing is cached."""

    def __init__(self, service, db, *, clock=None) -> None:
        self.service = service
        self.db = db
        self.clock = clock or utcnow

    def _counts(self, session) -> dict[str, dict[str, int]]:
        helpers = {
            int(row[0]): {
                "completed": int(row[1] or 0),
                "rejected": int(row[2] or 0),
            }
            for row in session.query(
                CooperationHelper.id,
                CooperationHelper.completed_tasks,
                CooperationHelper.rejected_tasks,
            ).all()
        }
        dismissed = dict(
            session.query(CooperationReport.helper_id, func.count())
            .filter(
                CooperationReport.status == "dismissed",
                CooperationReport.helper_id.isnot(None),
            )
            .group_by(CooperationReport.helper_id)
            .all()
        )
        abandoned = dict(
            session.query(CooperationTask.helper_id, func.count())
            .filter(
                CooperationTask.release_reason.in_(("skipped", "reported")),
            )
            .group_by(CooperationTask.helper_id)
            .all()
        )
        open_tasks = dict(
            session.query(CooperationTask.helper_id, func.count())
            .filter(CooperationTask.status.in_(OPEN_TASK_STATUSES))
            .group_by(CooperationTask.helper_id)
            .all()
        )
        for helper_id, counts in helpers.items():
            counts["dismissed"] = int(dismissed.get(helper_id, 0))
            counts["abandoned"] = int(abandoned.get(helper_id, 0))
            counts["open"] = int(open_tasks.get(helper_id, 0))
        return helpers

    @staticmethod
    def _row(helper: CooperationHelper, counts: dict[str, int]) -> dict[str, Any]:
        completed = int(counts.get("completed", 0))
        rejected = int(counts.get("rejected", 0))
        dismissed = int(counts.get("dismissed", 0))
        abandoned = int(counts.get("abandoned", 0))
        score = score_of(
            completed=completed, rejected=rejected,
            dismissed=dismissed, abandoned=abandoned,
        )
        handled = completed + rejected
        success_rate = round(completed / handled * 100.0, 1) if handled else 0.0
        claims = dismissed
        false_ratio = round(dismissed / handled, 2) if handled else 0.0
        return {
            "id": int(helper.id),
            "name": helper.full_name or helper.username
            or helper.telegram_user_id or f"#{helper.id}",
            "telegram_user_id": helper.telegram_user_id or "",
            "status": helper.status or "",
            "completed": completed,
            "rejected": rejected,
            "dismissed_claims": claims,
            "abandoned": abandoned,
            "open_tasks": int(counts.get("open", 0)),
            "score": score,
            "level": level_for(score),
            "level_fa": LEVEL_FA.get(level_for(score), ""),
            "success_rate": success_rate,
            "false_claim_ratio": false_ratio,
            "needs_review": bool(false_ratio > FALSE_CLAIM_LIMIT and handled >= 3),
            "last_active_at": helper.last_active_at.isoformat()
            if helper.last_active_at else "",
        }

    def table(self, *, limit: int = 200) -> list[dict[str, Any]]:
        with self.db.session() as session:
            counts = self._counts(session)
            helpers = session.query(CooperationHelper).order_by(
                CooperationHelper.id
            ).limit(max(1, int(limit))).all()
            rows = [self._row(helper, counts.get(int(helper.id), {})) for helper in helpers]
        rows.sort(key=lambda row: (-row["score"], row["id"]))
        return rows

    def helper(self, helper_id: int, *, limit: int = 30) -> dict[str, Any]:
        with self.db.session() as session:
            helper = session.get(CooperationHelper, int(helper_id))
            if helper is None:
                raise ValueError("همکار پیدا نشد")
            counts = self._counts(session).get(int(helper.id), {})
            row = self._row(helper, counts)
            tasks = (
                session.query(CooperationTask)
                .filter(CooperationTask.helper_id == int(helper.id))
                .order_by(CooperationTask.id.desc())
                .limit(int(limit))
                .all()
            )
            history = [
                {
                    "task_id": int(task.id),
                    "group_id": int(task.group_id),
                    "status": task.status or "",
                    "release_reason": task.release_reason or "",
                    "assigned_at": task.assigned_at.isoformat() if task.assigned_at else "",
                    "finished_at": task.finished_at.isoformat() if task.finished_at else "",
                }
                for task in tasks
            ]
            reports = (
                session.query(CooperationReport)
                .filter(CooperationReport.helper_id == int(helper.id))
                .order_by(CooperationReport.id.desc())
                .limit(int(limit))
                .all()
            )
            claims = [
                {
                    "report_id": int(report.id),
                    "group_id": int(report.group_id or 0),
                    "reason": report.reason or "",
                    "status": report.status or "",
                    "created_at": report.created_at.isoformat()
                    if report.created_at else "",
                }
                for report in reports
            ]
        return {**row, "history": history, "claims": claims}

    def summary(self) -> dict[str, Any]:
        rows = self.table(limit=1000)
        levels: dict[str, int] = {}
        for row in rows:
            key = str(row["level"])
            levels[key] = levels.get(key, 0) + 1
        return {
            "helpers": len(rows),
            "levels": levels,
            "needs_review": sum(1 for row in rows if row["needs_review"]),
            "top": rows[:10],
            "generated_at": self.clock().isoformat(),
        }
