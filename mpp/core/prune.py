"""Conservative local data retention.

Nothing here is required for correctness, so every rule errs on the side of
keeping data:

- ``audit_logs`` is never pruned (accountability trail).
- Deliveries, jobs, messages and media attached to a non-final delivery
  (``pending`` / ``publishing`` / ``needs_manager_review`` / ``unknown_result``)
  are never touched, so a queued or parked forward cannot be lost.
- ``telegram_updates`` keeps the newest rows and the highest ``update_id`` so the
  Bot API polling offset can never regress.
- A media file on disk is removed only when no ``media_assets`` row points at it.

Defaults are deliberately long; ``dry_run`` is the default for the CLI.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..database.clock import utcnow
from ..database.models import (
    Delivery,
    DeliveryAttempt,
    MediaAsset,
    MessageMedia,
    MetricSample,
    TelegramUpdate,
)

# Statuses that mean "still owned by the engine": never prune around them.
PROTECTED_STATUSES = frozenset(
    {"pending", "publishing", "needs_manager_review", "unknown_result"}
)
TERMINAL_STATUSES = frozenset(
    {"published", "failed", "stopped", "expired", "expired_in_review"}
)


@dataclass
class PrunePlan:
    metrics: int = 0
    delivery_attempts: int = 0
    telegram_updates: int = 0
    media_assets: int = 0
    media_files: int = 0
    audit_logs: int = 0  # always 0: the audit trail is never pruned

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Pruner:
    def __init__(self, db, media_dir: Path | None = None,
                 clock: Callable[[], datetime] | None = None) -> None:
        self.db = db
        self.media_dir = Path(media_dir) if media_dir is not None else None
        self.clock = clock or utcnow

    # ------------------------------------------------------------------ rules

    def _plan(self, *, metrics_days: int, attempts_days: int, updates_days: int,
              updates_keep: int, media_days: int) -> tuple[PrunePlan, dict[str, list]]:
        now = self.clock()
        plan = PrunePlan()
        work: dict[str, list] = {
            "metrics": [],
            "attempts": [],
            "updates": [],
            "media": [],
        }
        with self.db.session() as session:
            metrics_cutoff = now - timedelta(days=max(1, metrics_days))
            work["metrics"] = [
                row.id
                for row in session.query(MetricSample.id)
                .filter(MetricSample.created_at < metrics_cutoff)
                .all()
            ]
            plan.metrics = len(work["metrics"])

            attempt_cutoff = now - timedelta(days=max(1, attempts_days))
            protected_deliveries = (
                session.query(Delivery.id)
                .filter(Delivery.status.in_(sorted(PROTECTED_STATUSES)))
                .subquery()
            )
            work["attempts"] = [
                row.id
                for row in session.query(DeliveryAttempt.id)
                .filter(
                    DeliveryAttempt.started_at < attempt_cutoff,
                    DeliveryAttempt.delivery_id.notin_(
                        session.query(protected_deliveries.c.id)
                    ),
                )
                .all()
            ]
            plan.delivery_attempts = len(work["attempts"])

            updates_cutoff = now - timedelta(days=max(1, updates_days))
            newest_ids = [
                row.id
                for row in session.query(TelegramUpdate.id)
                .order_by(TelegramUpdate.id.desc())
                .limit(max(1, updates_keep))
                .all()
            ]
            newest_keep = set(newest_ids)
            highest = session.query(TelegramUpdate.id).order_by(
                TelegramUpdate.update_id.desc()
            ).first()
            if highest is not None:
                newest_keep.add(int(highest[0]))
            work["updates"] = [
                row.id
                for row in session.query(TelegramUpdate.id)
                .filter(
                    TelegramUpdate.status == "processed",
                    TelegramUpdate.received_at < updates_cutoff,
                )
                .all()
                if int(row.id) not in newest_keep
            ]
            plan.telegram_updates = len(work["updates"])

            media_cutoff = now - timedelta(days=max(1, media_days))
            referenced = session.query(MessageMedia.media_asset_id)
            assets = (
                session.query(MediaAsset)
                .filter(
                    MediaAsset.created_at < media_cutoff,
                    MediaAsset.id.notin_(referenced),
                )
                .all()
            )
            work["media"] = [(asset.id, asset.storage_path) for asset in assets]
            plan.media_assets = len(work["media"])
        return plan, work

    def _delete_media_files(self, media: list[tuple[int, str]],
                            dry_run: bool) -> int:
        """Unlink files only inside the configured media directory."""
        removed = 0
        for _asset_id, storage_path in media:
            if not storage_path:
                continue
            path = Path(storage_path)
            if not path.exists():
                continue
            if self.media_dir is not None:
                try:
                    path.resolve().relative_to(self.media_dir.resolve())
                except ValueError:
                    continue  # outside our own storage: leave it alone
            if dry_run:
                removed += 1
                continue
            try:
                path.unlink()
                removed += 1
            except OSError:  # busy or already gone: the next pass retries
                log.debug("could not prune %s", path, exc_info=True)
        return removed

    # ------------------------------------------------------------------- run

    def run(self, *, dry_run: bool = True, metrics_days: int = 30,
            attempts_days: int = 90, updates_days: int = 14,
            updates_keep: int = 1000, media_days: int = 90,
            max_deletions: int = 5000) -> dict[str, Any]:
        plan, work = self._plan(
            metrics_days=metrics_days,
            attempts_days=attempts_days,
            updates_days=updates_days,
            updates_keep=updates_keep,
            media_days=media_days,
        )
        planned = plan.to_dict()
        # A hard ceiling per pass: a large backlog is drained over several
        # passes instead of producing an unbounded delete/IO burst.
        budget = max(0, int(max_deletions))
        skipped = 0
        for key in ("metrics", "attempts", "updates", "media"):
            items = work[key]
            if not items:
                continue
            if len(items) > budget:
                skipped += len(items) - budget
                work[key] = items[:budget]
            budget -= len(work[key])
        plan = PrunePlan(
            metrics=len(work["metrics"]),
            delivery_attempts=len(work["attempts"]),
            telegram_updates=len(work["updates"]),
            media_assets=len(work["media"]),
        )
        plan.media_files = self._delete_media_files(work["media"], dry_run=True)
        if dry_run:
            return {
                "dry_run": True,
                "would_delete": plan.to_dict(),
                "planned_before_cap": planned,
                "skipped_due_to_cap": skipped,
                "max_deletions": max_deletions,
                "protected": sorted(PROTECTED_STATUSES),
            }

        with self.db.session() as session:
            for model, key in (
                (MetricSample, "metrics"),
                (DeliveryAttempt, "attempts"),
                (TelegramUpdate, "updates"),
            ):
                ids = work[key]
                if ids:
                    session.query(model).filter(model.id.in_(ids)).delete(
                        synchronize_session=False
                    )
            media_ids = [asset_id for asset_id, _ in work["media"]]
            if media_ids:
                session.query(MediaAsset).filter(MediaAsset.id.in_(media_ids)).delete(
                    synchronize_session=False
                )
            session.commit()

        plan.media_files = self._delete_media_files(work["media"], dry_run=False)
        return {
            "dry_run": False,
            "deleted": plan.to_dict(),
            "planned_before_cap": planned,
            "skipped_due_to_cap": skipped,
            "max_deletions": max_deletions,
            "protected": sorted(PROTECTED_STATUSES),
        }
