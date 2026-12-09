"""Manual return of retired destinations to the send cycle.

The engine retires a destination after ``[maintenance] destination_fail_limit``
permission failures in a row (see ``DeliveryManager.note_destination_outcome``).
The only way back is a human: add the bot to the group, then run
``mpp unblock-destinations --apply``. Nothing here deletes rows, and nothing
touches a destination that the guard did not retire.
"""

from __future__ import annotations

import json
import logging

from ..database.models import AuditLog, Destination

log = logging.getLogger(__name__)


def retired_destinations(db, destination_ids: tuple[int, ...] = ()) -> list[dict]:
    """Destinations the permission guard took out of the send cycle."""
    with db.session() as session:
        query = session.query(Destination).filter(Destination.blocked_at.is_not(None))
        if destination_ids:
            query = query.filter(Destination.id.in_(destination_ids))
        rows = query.order_by(Destination.blocked_at.desc()).all()
        return [
            {
                "id": row.id,
                "title": row.title,
                "external_id": row.external_id,
                "blocked_at": row.blocked_at.isoformat(timespec="seconds")
                if row.blocked_at
                else None,
                "consecutive_failures": int(row.consecutive_failures or 0),
                "last_error_code": row.last_error_code,
                "last_error_message": row.last_error_message,
            }
            for row in rows
        ]


def blocked_count(db) -> int:
    with db.session() as session:
        return int(
            session.query(Destination).filter(Destination.blocked_at.is_not(None)).count()
        )


def unblock_destinations(
    db, destination_ids: tuple[int, ...] = (), *, dry_run: bool = True
) -> dict:
    """Re-enable retired destinations and reset their failure counter."""
    with db.session() as session:
        query = session.query(Destination).filter(Destination.blocked_at.is_not(None))
        if destination_ids:
            query = query.filter(Destination.id.in_(destination_ids))
        rows = query.order_by(Destination.id.asc()).all()
        report = {
            "dry_run": bool(dry_run),
            "candidates": len(rows),
            "unblocked": 0,
            "ids": [row.id for row in rows],
        }
        if dry_run or not rows:
            return report
        for row in rows:
            row.enabled = True
            row.blocked_at = None
            row.consecutive_failures = 0
            session.add(
                AuditLog(
                    actor="manager",
                    action="destination_unblocked",
                    target_type="destination",
                    target_id=str(row.id),
                    detail_json=json.dumps(
                        {"previous_error_code": row.last_error_code}, ensure_ascii=False
                    ),
                )
            )
        session.commit()
        report["unblocked"] = len(rows)
    log.info("unblocked %d destinations", len(rows))
    return report
