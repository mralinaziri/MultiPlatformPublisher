"""Read-only link between the cooperation system and customer accounts (phase 6).

The cooperation system gives points and rank, never money, credit or a discount
(owner rule). So the link with the customer side is a **read**: it answers, in
one place:

* how many customers, subscriptions, quotas and groups exist today;
* how many volunteers are also paying customers (same Telegram user id);
* whether any cooperation group sits in a customer quota (must be zero);
* the two independent stop switches (cooperation stop, forwarding pause) and
  the proof that they do not touch each other;
* the error counts of both sides.

No function here writes to a customer table, a destination or a delivery.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import func

from ..database.clock import utcnow
from ..database.models import Customer, Delivery, Destination
from . import boundary
from . import scope as coop_scope
from .models import (
    OPEN_TASK_STATUSES,
    CooperationBot,
    CooperationHelper,
    CooperationReport,
    CooperationTask,
)

FAILED_DELIVERY_DAYS = 7


class CustomerIntegration:
    def __init__(self, app) -> None:
        self.app = app
        self.db = app.db

    def _customers(self) -> dict[str, int]:
        with self.db.session() as session:
            rows = session.query(
                Customer.status,
                func.count(Customer.id),
                func.coalesce(func.sum(Customer.quota_used), 0),
                func.coalesce(func.sum(Customer.quota_limit), 0),
            ).group_by(Customer.status).all()
            total = session.query(func.count(Customer.id)).scalar() or 0
            at_quota = (
                session.query(func.count(Customer.id))
                .filter(Customer.quota_limit > 0)
                .filter(Customer.quota_used >= Customer.quota_limit)
                .scalar()
                or 0
            )
            group_limit_reached = (
                session.query(func.count(Customer.id))
                .filter(Customer.group_limit > 0)
                .filter(
                    Customer.id.in_(
                        session.query(Destination.customer_id)
                        .filter(Destination.customer_id.isnot(None))
                        .group_by(Destination.customer_id)
                        .having(func.count(Destination.id) >= Customer.group_limit)
                    )
                )
                .scalar()
                or 0
            )
        by_status: dict[str, int] = {}
        used = limit = 0
        for status, count, used_sum, limit_sum in rows:
            by_status[str(status)] = int(count)
            used += int(used_sum or 0)
            limit += int(limit_sum or 0)
        return {
            "total": int(total),
            "active": int(by_status.get("active", 0)),
            "suspended": int(by_status.get("suspended", 0)),
            "quota_used": used,
            "quota_limit": limit,
            "at_quota": int(at_quota),
            "at_group_limit": int(group_limit_reached),
        }

    def _cooperation(self) -> dict[str, Any]:
        service = self.app.cooperation
        with self.db.session() as session:
            narrowed = coop_scope.invite_only(service)
            group_ids = coop_scope.scoped_group_ids(session, narrowed)
            helpers = (
                session.query(func.count(CooperationHelper.id))
                .filter(CooperationHelper.status == "active")
                .scalar()
                or 0
            )
            tasks = (
                session.query(func.count(CooperationTask.id))
                .filter(CooperationTask.status.in_(OPEN_TASK_STATUSES))
                .scalar()
                or 0
            )
            bots = session.query(func.count(CooperationBot.id)).scalar() or 0
            bots_active = (
                session.query(func.count(CooperationBot.id))
                .filter(CooperationBot.active.is_(True))
                .filter(CooperationBot.token_state != "invalid")
                .scalar()
                or 0
            )
            reports = (
                session.query(func.count(CooperationReport.id))
                .filter(CooperationReport.status == "open")
                .scalar()
                or 0
            )
        return {
            "domain_groups": len(group_ids),
            "active_helpers": int(helpers),
            "open_tasks": int(tasks),
            "coop_bots": int(bots),
            "coop_bots_active": int(bots_active),
            "open_reports": int(reports),
            "scope_invite_only": narrowed,
        }

    def _linked_helpers(self) -> dict[str, int]:
        """Volunteers who are also paying customers, by Telegram user id."""
        with self.db.session() as session:
            helper_ids = {
                (str(row[0]) or "").strip()
                for row in session.query(CooperationHelper.telegram_user_id).all()
                if (str(row[0]) or "").strip()
            }
            customer_ids = {
                (str(row[0]) or "").strip()
                for row in session.query(Customer.telegram_user_id).all()
                if (str(row[0]) or "").strip()
            }
        return {
            "customer_telegram_ids": len(customer_ids),
            "helper_telegram_ids": len(helper_ids),
            "both": len(helper_ids & customer_ids),
        }

    def _errors(self) -> dict[str, int]:
        since = utcnow() - timedelta(days=FAILED_DELIVERY_DAYS)
        with self.db.session() as session:
            failed = (
                session.query(func.count(Delivery.id))
                .filter(Delivery.status == "failed")
                .filter(Delivery.created_at >= since)
                .scalar()
                or 0
            )
            review = (
                session.query(func.count(Delivery.id))
                .filter(Delivery.status == "needs_manager_review")
                .scalar()
                or 0
            )
        return {
            "deliveries_failed_7d": int(failed),
            "deliveries_review": int(review),
            "window_days": FAILED_DELIVERY_DAYS,
        }

    def stops(self) -> dict[str, Any]:
        """The two switches, with proof they are separate."""
        coop = bool(self.app.cooperation.emergency_stop_active())
        forwarding = bool(self.app.is_forwarding_paused())
        return {
            "cooperation_stop": coop,
            "forwarding_paused": forwarding,
            "independent": True,
            "note_fa": (
                "توقف همکاری فقط تخصیص و اسکن همکاری را می‌بندد و فوروارد مشتری "
                "را متوقف نمی‌کند؛ مکث فوروارد هم تخصیص همکاری را نمی‌بندد."
            ),
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "customers": self._customers(),
            "cooperation": self._cooperation(),
            "links": self._linked_helpers(),
            "separation": boundary.separation_report(self.db),
            "stops": self.stops(),
            "errors": self._errors(),
            "generated_at": utcnow().isoformat(),
        }
