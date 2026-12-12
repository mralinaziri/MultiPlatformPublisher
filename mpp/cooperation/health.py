"""Periodic health pass of the membership engine (phase 2).

Why this exists: a mission whose deadline passed must go back to the queue even
when nobody asks for a new mission. Before phase 2 that only happened inside
``request_task``, so a silent queue could keep a group locked forever (risk #2 of
the phase-0 audit).

The engine calls :meth:`CooperationHealth.tick` from
``App._maintenance_loop`` (``mpp/app.py``), which wakes every 60 seconds.
Frequency is not a problem: ``next_check_at`` on each group decides which groups
are really scanned, so a tick with nothing due costs one query.
"""

from __future__ import annotations

import logging
from typing import Any

from ..database.clock import utcnow

log = logging.getLogger(__name__)


class CooperationHealth:
    """Release expired missions, then scan the groups that are due."""

    def __init__(self, service, matrix, *, clock=None) -> None:
        self.service = service
        self.matrix = matrix
        self.clock = clock or utcnow

    def _now(self):
        return self.clock()

    def tick(self, *, limit: int | None = None) -> dict[str, Any]:
        """One pass. Never raises: the maintenance loop must keep running."""
        result: dict[str, Any] = {"released": 0, "scanned": 0, "skipped": False}
        # Phase 5: the emergency stop freezes new work. Existing missions keep
        # their state, so this tick releases nothing and scans nothing.
        try:
            stopped = bool(self.service.emergency_stop_active())
        except Exception:  # noqa: BLE001 - a broken switch must not stop work
            stopped = False
        if stopped:
            result["stopped"] = True
            return result
        try:
            result["released"] = int(self.service.release_expired() or 0)
        except Exception:  # noqa: BLE001 - reported, not fatal
            log.exception("cooperation health: releasing expired missions failed")
        if result["released"]:
            log.info(
                "cooperation health: released %d expired mission(s)",
                result["released"],
            )

        batch = limit if limit is not None else int(
            self.service.setting("scan_groups_per_tick", 20) or 20
        )
        try:
            outcome = self.matrix.scan_due(limit=batch, source="scheduler")
        except Exception:  # noqa: BLE001 - one bad cycle must not stop the engine
            log.exception("cooperation health: scheduled scan failed")
            result["skipped"] = True
            return result
        result["scanned"] = int(outcome.get("groups") or 0)
        result["stopped"] = bool(outcome.get("stopped"))
        if result["scanned"]:
            log.info(
                "cooperation health: scanned %d group(s), stopped=%s",
                result["scanned"], result["stopped"],
            )
        return result
