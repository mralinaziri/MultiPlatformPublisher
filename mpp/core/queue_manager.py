from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, text

from ..customers.gate import gate_sql
from ..database.clock import utcnow
from ..database.models import (
    Account,
    AuditLog,
    Delivery,
    Destination,
    PublicationJob,
)

CLAIM_SQL = text(
    f"""
    UPDATE deliveries
       SET status = 'publishing', updated_at = :now
     WHERE id = (
        SELECT d.id
          FROM deliveries d
          JOIN publication_jobs j ON j.id = d.job_id
          JOIN destinations de ON de.id = d.destination_id
          JOIN accounts a ON a.id = de.assigned_account_id
         WHERE d.status = 'pending'
           AND j.status IN ('queued', 'running')
           AND (j.expires_at IS NULL OR j.expires_at > :now)
           AND (d.not_before IS NULL OR d.not_before <= :now)
           AND de.assigned_account_id = :account_id
           AND de.enabled = 1
           AND a.enabled = 1
           AND (a.flood_until IS NULL OR a.flood_until <= :now)
           -- Product gate: a customer with no credit or an exhausted quota keeps
           -- their deliveries pending (not failed) so a top-up resumes them.
           -- The rule itself is defined once, in mpp/customers/gate.py.
           AND {gate_sql("de.customer_id")}
         ORDER BY j.priority DESC, j.created_at ASC, d.id ASC
         LIMIT 1
    )
    RETURNING id
    """
)

TERMINAL_STATUSES = {
    "published",
    "failed",
    "needs_manager_review",
    "expired_in_review",
    "expired",
    "stopped",
    "unknown_result",
}


@dataclass(frozen=True)
class ClaimedDelivery:
    delivery_id: int
    job_id: int
    message_id: int
    destination_id: int
    destination_platform: str
    destination_external_id: str
    operation_type: str
    attempts: int
    account_id: int | None = None


@dataclass(frozen=True)
class EnqueueResult:
    job_id: int
    delivery_ids: tuple[int, ...]
    created: bool


class QueueManager:
    def __init__(self, db, ttl_hours: float | None = None, metrics=None) -> None:
        """Durable queue. By default jobs NEVER expire (a VPN outage or a
        multi-day pause must not silently drop pending deliveries). Pass
        ttl_hours explicitly to re-enable auto-expiry."""
        self.db = db
        self.ttl = timedelta(hours=ttl_hours) if ttl_hours else None
        self.metrics = metrics

    def enqueue(
        self,
        message_id: int,
        routes,
        priority: int = 0,
        run_id: int | None = None,
        expires_at: datetime | None = None,
    ) -> EnqueueResult:
        """Idempotent enqueue: one active job per message.

        Re-running the pipeline for the same message (a retried collector
        flush, a crash between ingest and enqueue, a manual re-route) must not
        create a second job and double-post. Missing destinations are added to
        the existing active job; existing ones are left untouched.
        """
        with self.db.session() as session:
            active = (
                session.query(PublicationJob)
                .filter(
                    PublicationJob.message_id == message_id,
                    PublicationJob.status.in_(["queued", "running"]),
                )
                .order_by(PublicationJob.id.asc())
                .first()
            )
            if active is not None:
                existing = {
                    (delivery.destination_id, delivery.operation_type)
                    for delivery in active.deliveries
                }
                added = 0
                for route in routes:
                    key = (route.destination_id, route.operation_type)
                    if key in existing:
                        continue
                    session.add(
                        Delivery(
                            job_id=active.id,
                            destination_id=route.destination_id,
                            operation_type=route.operation_type,
                            status="pending",
                        )
                    )
                    existing.add(key)
                    added += 1
                session.commit()
                session.refresh(active)
                delivery_ids = tuple(sorted(d.id for d in active.deliveries))
                if added and self.metrics is not None:
                    self.metrics.incr("delivery_enqueued", float(added))
                return EnqueueResult(active.id, delivery_ids, False)

            job = PublicationJob(
                message_id=message_id,
                run_id=run_id,
                status="queued",
                priority=priority,
                expires_at=expires_at if expires_at is not None else (
                    utcnow() + self.ttl if self.ttl is not None else None
                ),
            )
            session.add(job)
            session.flush()

            delivery_ids: list[int] = []
            for route in routes:
                delivery = Delivery(
                    job_id=job.id,
                    destination_id=route.destination_id,
                    operation_type=route.operation_type,
                    status="pending",
                )
                session.add(delivery)
                session.flush()
                delivery_ids.append(delivery.id)

            session.commit()
            if self.metrics is not None:
                self.metrics.incr("job_enqueued")
                self.metrics.incr("delivery_enqueued", float(len(delivery_ids)))
            return EnqueueResult(job.id, tuple(delivery_ids), True)

    def claim_next(self, account_id: int) -> ClaimedDelivery | None:
        now = utcnow()
        with self.db.session() as session:
            delivery_id = session.execute(
                CLAIM_SQL, {"account_id": account_id, "now": now}
            ).scalar()
            if not delivery_id:
                return None

            delivery = session.get(Delivery, int(delivery_id))
            job = session.get(PublicationJob, delivery.job_id)
            destination = session.get(Destination, delivery.destination_id)

            if job.status == "queued":
                job.status = "running"
                job.started_at = now

            claimed = ClaimedDelivery(
                delivery_id=delivery.id,
                job_id=job.id,
                message_id=job.message_id,
                destination_id=destination.id,
                destination_platform=destination.platform,
                destination_external_id=destination.external_id,
                operation_type=delivery.operation_type,
                attempts=delivery.attempts,
                account_id=destination.assigned_account_id,
            )
            session.commit()
            return claimed

    def finish(self, delivery_id: int, status: str, *, remote_id: str | None = None,
               error_code: str | None = None, error_text: str | None = None,
               not_before: datetime | None = None,
               error_class: str | None = None) -> None:
        with self.db.session() as session:
            delivery = session.get(Delivery, delivery_id)
            if delivery is None:
                return
            delivery.status = status
            delivery.remote_id = remote_id
            delivery.last_error_code = error_code
            delivery.last_error_text = error_text
            delivery.error_class = error_class
            delivery.not_before = not_before
            session.commit()
            self._finalize_job(session, delivery.job_id)
            session.commit()

    def _finalize_job(self, session, job_id: int) -> None:
        job = session.get(PublicationJob, job_id)
        if job is None:
            return
        statuses = [d.status for d in job.deliveries]
        if not statuses or any(s not in TERMINAL_STATUSES for s in statuses):
            return
        if all(s == "published" for s in statuses):
            job.status = "completed"
        elif all(s == "failed" for s in statuses):
            job.status = "failed"
        elif all(s in ("stopped", "expired") for s in statuses):
            # Expired rows are retired, not failed: the job simply ended.
            job.status = "stopped"
        else:
            job.status = "partial"
        job.finished_at = utcnow()

    def finalize_job(self, job_id: int) -> None:
        with self.db.session() as session:
            self._finalize_job(session, job_id)
            session.commit()

    def expire_due(self) -> int:
        """Retire jobs past their own expiry (returns the job count)."""
        now = utcnow()
        expired = 0
        with self.db.session() as session:
            jobs = (
                session.query(PublicationJob)
                .filter(
                    PublicationJob.status.in_(["queued", "running"]),
                    PublicationJob.expires_at.is_not(None),
                    PublicationJob.expires_at <= now,
                )
                .all()
            )
            for job in jobs:
                job.status = "expired"
                job.finished_at = now
                job.cancel_reason = "TTL_EXPIRED"
                expired += 1

            delivery_ids = [d.id for job in jobs for d in job.deliveries if d.status == "pending"]
            if delivery_ids:
                session.query(Delivery).filter(Delivery.id.in_(delivery_ids)).update(
                    {
                        Delivery.status: "stopped",
                        Delivery.last_error_code: "TTL_EXPIRED",
                        Delivery.last_error_text: "job TTL expired before publishing",
                    },
                    synchronize_session=False,
                )
            session.commit()
        return expired

    def expire_stale_deliveries(self, ttl_hours: float, *, dry_run: bool = False) -> dict:
        """Move ``pending`` deliveries older than ``ttl_hours`` to ``expired``.

        Not ``failed``: nothing was sent and no platform error happened, so the
        error statistics must not see it. ``0`` or a negative value disables the
        sweep (the historical "nothing ever expires" behaviour).
        """
        try:
            hours = float(ttl_hours)
        except (TypeError, ValueError):
            hours = 0.0
        if hours <= 0:
            return {"cutoff": None, "deliveries": 0, "dry_run": dry_run}
        now = utcnow()
        cutoff = now - timedelta(hours=hours)
        with self.db.session() as session:
            query = session.query(Delivery).filter(
                Delivery.status == "pending",
                Delivery.created_at < cutoff,
            )
            if dry_run:
                return {
                    "cutoff": cutoff.isoformat(timespec="seconds"),
                    "deliveries": int(query.count()),
                    "dry_run": True,
                }
            job_ids = [int(row[0]) for row in query.with_entities(Delivery.job_id).distinct()]
            moved = int(
                query.update(
                    {
                        Delivery.status: "expired",
                        Delivery.last_error_code: "TTL_EXPIRED_DELIVERY",
                        Delivery.last_error_text: (
                            f"pending longer than {hours:g}h; never sent"
                        ),
                        Delivery.updated_at: now,
                    },
                    synchronize_session=False,
                )
                or 0
            )
            # A job that just lost its last pending delivery must not stay
            # `queued` forever; the normal state machine decides its outcome.
            for job_id in job_ids:
                self._finalize_job(session, job_id)
            session.commit()
        return {"cutoff": cutoff.isoformat(timespec="seconds"), "deliveries": moved, "dry_run": False}

    def stop_stale_pending(
        self,
        cutoff: datetime,
        *,
        reason: str = "stale_cleanup",
        dry_run: bool = True,
        target_status: str = "stopped",
    ) -> dict:
        """Stop ``pending`` deliveries created before ``cutoff``.

        Quarantine, not deletion: the row keeps its audit trail and only moves
        along the allowed transition ``pending -> stopped``. Every affected job
        gets one ``audit_logs`` entry; a job left with no pending delivery is
        finalized through the normal state machine. ``reason`` is stored in the
        audit detail and in ``last_error_text`` so a later reviewer can tell a
        stale sweep from a real failure.
        """
        now = utcnow()
        target = "expired" if str(target_status).lower() == "expired" else "stopped"
        code = "TTL_EXPIRED_DELIVERY" if target == "expired" else "STALE_PENDING"
        with self.db.session() as session:
            rows = (
                session.query(Delivery.id, Delivery.job_id)
                .filter(
                    Delivery.status == "pending",
                    Delivery.created_at < cutoff,
                )
                .order_by(Delivery.job_id.asc(), Delivery.id.asc())
                .all()
            )
            by_job: dict[int, list[int]] = {}
            for delivery_id, job_id in rows:
                by_job.setdefault(int(job_id), []).append(int(delivery_id))

            if dry_run:
                return {
                    "dry_run": True,
                    "cutoff": cutoff.isoformat(timespec="seconds"),
                    "reason": reason,
                    "target_status": target,
                    "jobs": len(by_job),
                    "deliveries": len(rows),
                    "by_job": [
                        {"job_id": job_id, "deliveries": len(ids)}
                        for job_id, ids in by_job.items()
                    ],
                }

            stopped = 0
            finalized: list[int] = []
            for job_id, delivery_ids in by_job.items():
                updated = (
                    session.query(Delivery)
                    .filter(
                        Delivery.id.in_(delivery_ids),
                        Delivery.status == "pending",
                    )
                    .update(
                        {
                            Delivery.status: target,
                            Delivery.last_error_code: code,
                            Delivery.last_error_text: (
                                f"pending at cutoff {cutoff.isoformat(timespec='seconds')} "
                                f"({reason})"
                            ),
                            Delivery.updated_at: now,
                        },
                        synchronize_session=False,
                    )
                )
                stopped += int(updated or 0)
                session.add(
                    AuditLog(
                        actor="manager",
                        action="stop_stale_pending",
                        target_type="job",
                        target_id=str(job_id),
                        detail_json=json.dumps(
                            {
                                "deliveries": int(updated or 0),
                                "reason": reason,
                                "cutoff": cutoff.isoformat(timespec="seconds"),
                            },
                            ensure_ascii=False,
                        ),
                    )
                )
                remaining = (
                    session.query(func.count(Delivery.id))
                    .filter(
                        Delivery.job_id == job_id,
                        Delivery.status.in_(["pending", "publishing"]),
                    )
                    .scalar()
                )
                if not remaining:
                    self._finalize_job(session, job_id)
                    finalized.append(job_id)
            session.commit()

        return {
            "dry_run": False,
            "cutoff": cutoff.isoformat(timespec="seconds"),
            "reason": reason,
            "jobs": len(by_job),
            "deliveries": stopped,
            "finalized_jobs": finalized,
        }

    def stats(self) -> dict:
        with self.db.session() as session:
            rows = (
                session.query(Delivery.status, func.count(Delivery.id))
                .group_by(Delivery.status)
                .all()
            )
            by_status = {status: count for status, count in rows}
            oldest = (
                session.query(func.min(Delivery.created_at))
                .filter(Delivery.status == "pending")
                .scalar()
            )
            oldest_age = int((utcnow() - oldest).total_seconds()) if oldest else 0
            queued_jobs = (
                session.query(func.count(PublicationJob.id))
                .filter(PublicationJob.status.in_(["queued", "running"]))
                .scalar()
            ) or 0
            return {
                "by_status": by_status,
                "pending": by_status.get("pending", 0),
                "publishing": by_status.get("publishing", 0),
                # Stale rows left alone by the TTL sweep; kept apart from
                # `failed` so the error rate stays honest.
                "expired": by_status.get("expired", 0),
                "needs_manager_review": by_status.get("needs_manager_review", 0),
                "unknown_result": by_status.get("unknown_result", 0),
                "active_jobs": queued_jobs,
                "paused_accounts": self.paused_accounts(),
                "oldest_pending_seconds": oldest_age,
            }

    def account_ids_with_work(self) -> list[int]:
        with self.db.session() as session:
            rows = (
                session.query(Destination.assigned_account_id)
                .join(Delivery, Delivery.destination_id == Destination.id)
                .join(PublicationJob, PublicationJob.id == Delivery.job_id)
                .join(Account, Account.id == Destination.assigned_account_id)
                .filter(
                    Delivery.status == "pending",
                    Destination.enabled.is_(True),
                    Destination.assigned_account_id.is_not(None),
                    PublicationJob.status.in_(["queued", "running"]),
                    Account.enabled.is_(True),
                    (Account.flood_until.is_(None))
                    | (Account.flood_until <= utcnow()),
                    # Same gate as CLAIM_SQL (defined in mpp/customers/gate.py):
                    # an exhausted customer leaves work queued, so the account is
                    # not busy-polled.
                    text(gate_sql("destinations.customer_id")),
                )
                .distinct()
                .all()
            )
            return [row[0] for row in rows]

    def release_claim(self, delivery_id: int, *, not_before: datetime | None = None) -> None:
        """Return an un-sent claim to the queue without spending an attempt."""
        with self.db.session() as session:
            delivery = session.get(Delivery, delivery_id)
            if delivery is None or delivery.status != "publishing":
                return
            delivery.status = "pending"
            delivery.attempts = max(0, delivery.attempts - 1)
            delivery.not_before = not_before
            delivery.updated_at = utcnow()
            session.commit()

    def reap_stale_claims(self, lease_seconds: float = 600.0) -> int:
        """Move `publishing` rows whose lease expired to `unknown_result`.

        A hung process (not a crash, which startup recovery handles) must not
        block the queue forever; the result is ambiguous, so it is never
        auto-resent.
        """
        cutoff = utcnow() - timedelta(seconds=max(1.0, lease_seconds))
        reaped = 0
        job_ids: set[int] = set()
        with self.db.session() as session:
            rows = (
                session.query(Delivery)
                .filter(
                    Delivery.status == "publishing",
                    Delivery.updated_at <= cutoff,
                )
                .all()
            )
            for delivery in rows:
                delivery.status = "unknown_result"
                delivery.last_error_code = "STALE_CLAIM"
                delivery.last_error_text = (
                    "publishing claim lease expired; result is ambiguous, "
                    "manual review required"
                )
                delivery.updated_at = utcnow()
                job_ids.add(delivery.job_id)
                reaped += 1
            for job_id in job_ids:
                self._finalize_job(session, job_id)
            session.commit()
        return reaped

    def pause_account(self, destination_id: int, seconds: int) -> int | None:
        """Pause only the account owning this destination (FloodWait semantics)."""
        with self.db.session() as session:
            destination = session.get(Destination, destination_id)
            if destination is None or destination.assigned_account_id is None:
                return None
            account = session.get(Account, destination.assigned_account_id)
            if account is None:
                return None
            account.flood_until = utcnow() + timedelta(seconds=max(1, seconds))
            session.commit()
            return account.id

    def paused_accounts(self) -> list[dict]:
        now = utcnow()
        with self.db.session() as session:
            rows = (
                session.query(Account)
                .filter(Account.flood_until.is_not(None), Account.flood_until > now)
                .all()
            )
            return [
                {
                    "account_id": account.id,
                    "platform": account.platform,
                    "label": account.label,
                    "paused_for_seconds": int((account.flood_until - now).total_seconds()),
                }
                for account in rows
            ]
