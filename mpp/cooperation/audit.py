"""Membership audit trail (phase 5).

Every sensitive membership action writes one append-only row here: who, when,
what, and the ids the owner needs to trace it. The writer never raises. A
missing table (an old database copy that has not migrated yet) is logged once
and the action continues: losing an audit row is bad, but stopping a scan
because of it is worse.

No value stored here is secret: ids, counts, verdicts and error codes only.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from ..database.clock import utcnow
from .models import MembershipAuditLog

log = logging.getLogger(__name__)

_warned = False


def record(
    db,
    *,
    actor: str,
    action: str,
    entity_type: str = "group",
    entity_id: int | None = None,
    group_id: int | None = None,
    bot_id: int | None = None,
    task_id: int | None = None,
    helper_id: int | None = None,
    detail: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> bool:
    """Write one audit row. Returns False when the table is not available."""
    global _warned
    try:
        payload = json.dumps(detail or {}, ensure_ascii=False, default=str)[:4000]
        with db.session() as session:
            session.add(
                MembershipAuditLog(
                    actor=str(actor or "system")[:64],
                    action=str(action or "")[:64],
                    entity_type=str(entity_type or "group")[:24],
                    entity_id=int(entity_id) if entity_id else None,
                    group_id=int(group_id) if group_id else None,
                    bot_id=int(bot_id) if bot_id else None,
                    task_id=int(task_id) if task_id else None,
                    helper_id=int(helper_id) if helper_id else None,
                    detail_json=payload,
                    created_at=now or utcnow(),
                )
            )
            session.commit()
        return True
    except SQLAlchemyError:
        if not _warned:
            log.warning("membership audit log is not available in this database",
                        exc_info=True)
            _warned = True
        return False


def rows(db, *, limit: int = 200, actor: str = "", action: str = "") -> list[dict[str, Any]]:
    """Newest first, for the panel. A missing table gives an empty list."""
    try:
        with db.session() as session:
            query = session.query(MembershipAuditLog)
            if actor:
                query = query.filter(MembershipAuditLog.actor == actor)
            if action:
                query = query.filter(MembershipAuditLog.action == action)
            items = query.order_by(MembershipAuditLog.id.desc()).limit(int(limit)).all()
            return [
                {
                    "id": int(row.id),
                    "actor": row.actor or "",
                    "action": row.action or "",
                    "entity_type": row.entity_type or "",
                    "entity_id": row.entity_id,
                    "group_id": row.group_id,
                    "bot_id": row.bot_id,
                    "task_id": row.task_id,
                    "helper_id": row.helper_id,
                    "detail": _json(row.detail_json),
                    "created_at": row.created_at.isoformat() if row.created_at else "",
                }
                for row in items
            ]
    except SQLAlchemyError:
        log.debug("membership audit rows unreadable", exc_info=True)
        return []


def _json(text: str | None) -> dict[str, Any]:
    try:
        value = json.loads(text or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}
