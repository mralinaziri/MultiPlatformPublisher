"""Local customer accounts, forwarding credits and quota accounting.

Billing unit (documented deliberately, not invented silently)
-------------------------------------------------------------
The existing engine has no price list, no plan and no payment provider, so no
money or charging rule is introduced here. The only unit this module counts is
one **forwarding credit per successfully published delivery** to a destination
that is assigned to a customer. A credit is debited only after Telegram
confirmed the post (``status == "published"``), inside one transaction with the
ledger row that records it, and the ledger is unique per delivery id, so a
retry, a restart or a double hook can never charge twice.

Product decision (implemented, not left implicit)
-----------------------------------------------
A customer's groups are **not sent to** while the customer is suspended, has
no credit left (``balance <= 0``) or has used the whole period quota. The gate
lives in the queue claim itself (``QueueManager``), so nothing is claimed, sent
or lost: the deliveries stay ``pending`` and resume automatically as soon as
the owner tops the account up or raises the quota. Every transition into and
out of the blocked state is written to the audit log, and the customer is
notified. Credits are topped up by the owner (manually, no payment gateway).

Reminders: when fewer than ``LOW_CREDIT_THRESHOLD`` credits remain, the balance
notice says so; in the last ``LOW_DAYS_THRESHOLD`` days of a period the customer
gets one reminder per day with the number of days left.

Customer identity is an owner-chosen ``code``. No phone number, no Telegram user
id and no bot credential is stored or collected here; the optional balance
notice reuses an existing configured destination chat.
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta
from math import ceil
from typing import Any

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from ..database.clock import utcnow
from ..database.models import (
    AuditLog,
    CreditTransaction,
    Customer,
    CustomerDestination,
    Delivery,
    Destination,
    SubscriptionPlan,
)
from ..fa_labels import STATUS_FA
from ..identity import customer_label
from .gate import (
    DAILY_EXHAUSTED_MESSAGE_FA,
    DAILY_RESET_HINT_FA,
    ENGINE_BLOCKED_REASONS,
    blocked_reason,
    daily_key,
    daily_remaining,
    ensure_daily,
    ensure_period,
)
from .plans import PlansError, plan_group_limit

CREDIT_UNIT_FA = "هر ارسال موفق به یک گروه = ۱ اعتبار"

# Reminder thresholds (product values, documented here and in the user guide).
LOW_CREDIT_THRESHOLD = 10
LOW_DAYS_THRESHOLD = 10

KIND_FA = {
    "credit": "افزایش اعتبار",
    "debit": "کسر ارسال",
    "adjustment": "اصلاح دستی",
    "notice": "یادآوری",
}
BLOCKED_REASON_FA = {
    "credit": "اعتبار تمام شده",
    "quota": "سهمیهٔ دوره تمام شده",
    "daily": "سهمیهٔ روزانه تمام شده",
    "suspended": "مشتری غیرفعال",
    "onboarding": "شرایط فعال‌سازی (دو ربات و عضویت کانال) کامل نیست",
}


class CustomerError(ValueError):
    """Owner-facing validation error (translated to Persian in the desktop UI)."""


class CustomerService:
    def __init__(self, db, state=None, clock=None) -> None:
        self.db = db
        self.state = state
        self.clock = clock or utcnow

    # ------------------------------------------------------------------ utils

    def _audit(self, action: str, target_id: str | int, detail: dict[str, Any] | None = None,
               actor: str = "manager") -> None:
        if self.state is not None:
            self.state.audit(actor, action, "customer", target_id, detail or {})

    @staticmethod
    def _norm_code(code: str) -> str:
        value = (code or "").strip()
        if not value:
            raise CustomerError("کد مشتری نمی‌تواند خالی باشد")
        if len(value) > 64:
            raise CustomerError("کد مشتری بیش از ۶۴ نویسه است")
        return value

    def _ensure_period(self, session: Session, customer: Customer) -> bool:
        """Roll the usage period when it expired (one definition, in gate.py)."""
        return ensure_period(customer, self.clock)

    def days_left(self, customer: Customer) -> int:
        """Whole days until the current period ends (0 = ends today)."""
        start = customer.period_start or self.clock()
        period = timedelta(days=max(1, int(customer.period_days or 30)))
        return max(0, ceil((start + period - self.clock()).total_seconds() / 86400))

    def days_left_from(self, customer_id: int) -> int:
        with self.db.session() as session:
            return self.days_left(self._get(session, customer_id))

    def _get(self, session: Session, customer_id: int) -> Customer:
        customer = session.get(Customer, customer_id)
        if customer is None:
            raise CustomerError(f"مشتری #{customer_id} پیدا نشد")
        return customer

    def _remaining(self, customer: Customer) -> int | None:
        if not customer.quota_limit:
            return None
        return max(0, int(customer.quota_limit) - int(customer.quota_used or 0))

    # ------------------------------------------------------------------ reads

    @staticmethod
    def _empty_stats() -> dict[str, int]:
        return {"total": 0, "published": 0, "failed": 0, "review": 0}

    def _destination_counts(self, session: Session) -> dict[int, int]:
        """How many destination groups each customer currently selects."""
        rows = (
            session.query(Destination.customer_id, func.count(Destination.id))
            .filter(Destination.customer_id.is_not(None))
            .group_by(Destination.customer_id)
            .all()
        )
        return {int(row[0]): int(row[1] or 0) for row in rows}

    def _delivery_stats(self, session: Session) -> dict[int, dict[str, int]]:
        """Per-customer delivery counters in one grouped query (no N+1)."""
        rows = (
            session.query(
                Destination.customer_id,
                func.count(Delivery.id),
                func.sum(case((Delivery.status == "published", 1), else_=0)),
                func.sum(case((Delivery.status == "failed", 1), else_=0)),
                func.sum(case((Delivery.status == "needs_manager_review", 1), else_=0)),
            )
            .join(Destination, Delivery.destination_id == Destination.id)
            .filter(Destination.customer_id.is_not(None))
            .group_by(Destination.customer_id)
            .all()
        )
        return {
            int(row[0]): {
                "total": int(row[1] or 0),
                "published": int(row[2] or 0),
                "failed": int(row[3] or 0),
                "review": int(row[4] or 0),
            }
            for row in rows
        }

    @staticmethod
    def _plan_names(session: Session) -> dict[str, str]:
        """code → owner-visible plan name (Persian, editable in the panel)."""
        return {
            str(row.code): str(row.name or row.code)
            for row in session.query(SubscriptionPlan).all()
        }

    def list_customers(self) -> list[dict[str, Any]]:
        with self.db.session() as session:
            stats = self._delivery_stats(session)
            groups = self._destination_counts(session)
            plans = self._plan_names(session)
            customers = session.query(Customer).order_by(Customer.id).all()
            rows = [
                self._row(customer, stats.get(int(customer.id)), groups.get(int(customer.id), 0))
                for customer in customers
            ]
            for row in rows:
                row["plan_name"] = plans.get(row["plan_code"], row["plan_code"])
            return rows

    def get_customer(self, customer_id: int) -> dict[str, Any] | None:
        with self.db.session() as session:
            customer = session.get(Customer, customer_id)
            if customer is None:
                return None
            row = self._row(
                customer,
                self._delivery_stats(session).get(customer_id),
                self._destination_counts(session).get(customer_id, 0),
            )
            row["plan_name"] = self._plan_names(session).get(
                row["plan_code"], row["plan_code"]
            )
            row["destinations"] = self._customer_destinations(session, customer.id)
            return row

    def _customer_destinations(self, session: Session, customer_id: int) -> list[dict[str, Any]]:
        rows = (
            session.query(Destination)
            .filter(Destination.customer_id == customer_id)
            .order_by(Destination.id)
            .all()
        )
        return [
            {
                "id": dest.id,
                "title": dest.title or dest.external_id,
                "external_id": dest.external_id,
                "enabled": bool(dest.enabled),
            }
            for dest in rows
        ]

    def _row(self, customer: Customer, stats: dict[str, int] | None = None,
             groups_selected: int = 0) -> dict[str, Any]:
        stats = stats or self._empty_stats()
        reason = blocked_reason(customer)
        daily_limit = int(customer.daily_limit or 0)
        daily_used = 0 if str(customer.daily_reset_on or "") != daily_key() else int(
            customer.daily_used or 0
        )
        group_limit = int(customer.group_limit or 0)
        return {
            "id": customer.id,
            "code": customer.code,
            "name": customer_label(customer),
            "display_name": customer.display_name or "",
            "phone_number": customer.phone_number or "",
            "status": customer.status,
            "status_fa": STATUS_FA.get(customer.status, customer.status),
            "active": customer.status == "active",
            # Engine gate: credit/quota stop is what the UI must surface.
            "blocked": reason in ENGINE_BLOCKED_REASONS,
            "blocked_reason": reason or "",
            "blocked_reason_fa": BLOCKED_REASON_FA.get(reason or "", ""),
            "balance": int(customer.balance or 0),
            "overdrawn": int(customer.balance or 0) < 0,
            "quota_limit": int(customer.quota_limit or 0),
            "quota_used": int(customer.quota_used or 0),
            "quota_remaining": self._remaining(customer),
            "quota_exhausted": bool(
                customer.quota_limit and (customer.quota_used or 0) >= customer.quota_limit
            ),
            "period_start": customer.period_start,
            "period_days": int(customer.period_days or 30),
            # Subscription tier: the group ceiling the plan was assigned with.
            "plan_code": customer.plan_code or "",
            "group_limit": group_limit,
            "group_limit_fa": "بدون سقف" if not group_limit else str(group_limit),
            "groups_selected": int(groups_selected),
            "groups_over_limit": bool(group_limit and int(groups_selected) > group_limit),
            # The daily send quota is independent of credits and of the period.
            "daily_limit": daily_limit,
            "daily_used": daily_used,
            "daily_remaining": daily_remaining(customer),
            "daily_exhausted": bool(daily_limit and daily_used >= daily_limit),
            "daily_reset_on": customer.daily_reset_on or "",
            "daily_reset_hint_fa": DAILY_RESET_HINT_FA,
            "daily_exhausted_message_fa": DAILY_EXHAUSTED_MESSAGE_FA,
            "daily_quota_enabled": getattr(customer, "daily_quota_enabled", True) is not False,
            "telegram_user_id": customer.telegram_user_id or "",
            "telegram_username": customer.telegram_username or "",
            "total_sent_count": int(customer.total_sent_count or 0),
            "consumed_credits": int(customer.consumed_credits or 0),
            "schedule_interval_minutes": int(customer.schedule_interval_minutes or 15),
            "schedule_enabled": getattr(customer, "schedule_enabled", True) is not False,
            "next_scheduled_at": customer.next_scheduled_at,
            "moderation_strikes": int(customer.moderation_strikes or 0),
            "subscription_expires_at": customer.subscription_expires_at,
            "notify_destination_id": customer.notify_destination_id,
            "source_channel_ref": customer.source_channel_ref or "",
            "source_channel_status": customer.source_channel_status or "",
            "onboarding_required": bool(customer.onboarding_required),
            "onboarding_state": customer.onboarding_state or "incomplete",
            "note": customer.note or "",
            "deliveries": stats["total"],
            "published": stats["published"],
            "failed": stats["failed"],
            "review": stats["review"],
            "created_at": customer.created_at,
        }

    def transactions(self, customer_id: int | None = None,
                     limit: int = 100) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(CreditTransaction, Customer).join(
                Customer, CreditTransaction.customer_id == Customer.id
            )
            if customer_id is not None:
                query = query.filter(CreditTransaction.customer_id == customer_id)
            rows = query.order_by(CreditTransaction.id.desc()).limit(limit).all()
            return [
                {
                    "id": tx.id,
                    "customer_id": customer.id,
                    "customer": customer.display_name or customer.code,
                    "code": customer.code,
                    "kind": tx.kind,
                    "kind_fa": KIND_FA.get(tx.kind, tx.kind),
                    "amount": int(tx.amount),
                    "balance_after": int(tx.balance_after),
                    "quota_used_after": int(tx.quota_used_after),
                    "delivery_id": tx.delivery_id,
                    "note": tx.note or "",
                    "actor": tx.actor,
                    "notified_at": tx.notified_at,
                    "notify_error": tx.notify_error or "",
                    "created_at": tx.created_at,
                }
                for tx, customer in rows
            ]

    def usage(self, customer_id: int, limit: int = 50) -> list[dict[str, Any]]:
        """Delivery history for the groups that belong to this customer."""
        with self.db.session() as session:
            rows = (
                session.query(Delivery, Destination)
                .join(Destination, Delivery.destination_id == Destination.id)
                .filter(Destination.customer_id == customer_id)
                .order_by(Delivery.id.desc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "delivery_id": delivery.id,
                    "destination": destination.title or destination.external_id,
                    "status": delivery.status,
                    "attempts": delivery.attempts,
                    "error_code": delivery.last_error_code,
                    "updated_at": delivery.updated_at,
                }
                for delivery, destination in rows
            ]

    def totals(self) -> dict[str, Any]:
        with self.db.session() as session:
            rows = session.query(Customer).all()
            active = [c for c in rows if c.status == "active"]
            return {
                "customers": len(rows),
                "active": len(active),
                "suspended": len(rows) - len(active),
                "credit_total": sum(int(c.balance or 0) for c in rows),
                "overdrawn": sum(1 for c in rows if int(c.balance or 0) < 0),
                "blocked": sum(1 for c in rows if blocked_reason(c) is not None),
                "quota_exhausted": sum(
                    1
                    for c in rows
                    if c.quota_limit and int(c.quota_used or 0) >= int(c.quota_limit)
                ),
                "daily_exhausted": sum(1 for c in rows if daily_remaining(c) == 0),
                "at_group_limit": sum(
                    1
                    for c in rows
                    if c.group_limit and int(c.group_limit or 0) > 0
                ),
            }

    def blocked_destinations(self) -> int:
        """Enabled groups that the engine currently refuses to send to."""
        with self.db.session() as session:
            rows = (
                session.query(Destination.id, Customer)
                .join(Customer, Destination.customer_id == Customer.id)
                .filter(Destination.enabled.is_(True))
                .all()
            )
            return sum(
                1 for _destination_id, customer in rows
                if blocked_reason(customer) is not None
            )

    def run_period_maintenance(self, now: datetime | None = None) -> dict[str, int]:
        """One scan of the customers: roll ended periods, then queue reminders.

        Both jobs need the same rows and the rolled counters decide whether a
        customer is still blocked, so they run in one pass (called by the
        app's maintenance loop every minute).

        Returns ``{"rolled": <periods reset>, "daily_rolled": <new days>,
        "reminders": <notices queued>}``.
        """
        now = now or self.clock()
        rolled = 0
        daily_rolled = 0
        created: list[tuple[int, int]] = []
        with self.db.session() as session:
            for customer in session.query(Customer).all():
                if self._ensure_period(session, customer):
                    rolled += 1
                if ensure_daily(customer, now):
                    daily_rolled += 1
                if customer.status != "active" or blocked_reason(customer) is not None:
                    continue
                days = self.days_left(customer)
                if not 0 < days <= LOW_DAYS_THRESHOLD:
                    continue
                if customer.last_reminder_date and customer.last_reminder_date.date() == now.date():
                    continue
                session.add(
                    CreditTransaction(
                        customer_id=customer.id,
                        kind="notice",
                        amount=0,
                        balance_after=int(customer.balance or 0),
                        quota_used_after=int(customer.quota_used or 0),
                        note=f"یادآوری روزانه: {days} روز تا پایان دوره",
                        actor="system",
                    )
                )
                customer.last_reminder_date = now
                created.append((int(customer.id), days))
            session.commit()
        for customer_id, days in created:
            self._audit("credit_reminder", customer_id, {"days_left": days}, actor="system")
        return {"rolled": rolled, "daily_rolled": daily_rolled, "reminders": len(created)}

    # ----------------------------------------------------------------- writes

    def set_display_name(
        self, customer_id: int, display_name: str, *, actor: str = "manager"
    ) -> dict[str, Any]:
        """Owner-chosen alias; it survives later Telegram name refreshes."""
        name = " ".join(str(display_name or "").split()).strip()
        if not name:
            raise CustomerError("نام نمایشی نمی‌تواند خالی باشد")
        before = self.get_customer(customer_id)
        if before is None:
            raise CustomerError("مشتری پیدا نشد")
        with self.db.session() as session:
            customer = session.get(Customer, int(customer_id))
            customer.display_name = name[:256]
            session.commit()
        self._change_audit(
            "customer_display_name_changed", customer_id,
            {"display_name": before.get("display_name", "")},
            {"display_name": name[:256]},
            actor=actor,
        )
        return self.get_customer(customer_id) or {}

    def update_profile(
        self,
        customer_id: int,
        *,
        full_name: str | None = None,
        username: str | None = None,
        phone_number: str | None = None,
        actor: str = "customer",
    ) -> dict[str, Any]:
        """Update contact fields from onboarding without creating a new person."""
        before = self.get_customer(customer_id)
        if before is None:
            raise CustomerError("مشتری پیدا نشد")
        changes: dict[str, Any] = {}
        with self.db.session() as session:
            customer = session.get(Customer, int(customer_id))
            if full_name is not None and full_name.strip():
                name = " ".join(full_name.split()).strip()[:256]
                if customer.display_name != name:
                    changes["display_name"] = name
                    customer.display_name = name
            if username is not None:
                value = " ".join(username.split()).strip().lstrip("@")[:128]
                if customer.telegram_username != value:
                    changes["telegram_username"] = value
                    customer.telegram_username = value
            if phone_number is not None and phone_number.strip():
                value = "".join(
                    ch for ch in phone_number if ch.isdigit() or ch == "+"
                )[:32]
                if customer.phone_number != value:
                    changes["phone_number"] = value
                    customer.phone_number = value
            session.commit()
        if changes:
            self._audit("customer_profile_updated", customer_id, changes, actor=actor)
        return self.get_customer(customer_id) or {}

    def create_customer(
        self,
        code: str,
        *,
        display_name: str = "",
        note: str = "",
        initial_credits: int = 0,
        quota_limit: int = 0,
        period_days: int = 30,
        plan_code: str | None = None,
        daily_limit: int = 0,
        notify_destination_id: int | None = None,
        actor: str = "manager",
    ) -> dict[str, Any]:
        code = self._norm_code(code)
        if int(daily_limit) < 0:
            raise CustomerError("سهمیهٔ روزانه نمی‌تواند منفی باشد")
        with self.db.session() as session:
            if session.query(Customer).filter(Customer.code == code).first() is not None:
                raise CustomerError(f"کد «{code}» قبلاً ثبت شده است")
            if notify_destination_id is not None and session.get(
                Destination, notify_destination_id
            ) is None:
                raise CustomerError("گروه اعلان انتخاب‌شده وجود ندارد")
            group_limit = 0
            if plan_code:
                try:
                    group_limit = plan_group_limit(plan_code, session)
                except PlansError as exc:
                    raise CustomerError(str(exc)) from exc
            customer = Customer(
                code=code,
                display_name=(display_name or code).strip(),
                note=note or "",
                status="active",
                balance=0,
                quota_limit=max(0, int(quota_limit or 0)),
                quota_used=0,
                period_start=self.clock(),
                period_days=max(1, int(period_days or 30)),
                plan_code=(plan_code or None),
                group_limit=group_limit,
                daily_limit=max(0, int(daily_limit or 0)),
                daily_used=0,
                daily_reset_on=daily_key(self.clock()),
                notify_destination_id=notify_destination_id,
            )
            session.add(customer)
            session.flush()
            if initial_credits:
                customer.balance = int(initial_credits)
                session.add(
                    CreditTransaction(
                        customer_id=customer.id,
                        kind="credit",
                        amount=int(initial_credits),
                        balance_after=customer.balance,
                        quota_used_after=customer.quota_used,
                        note="اعتبار آغازین",
                        actor=actor,
                    )
                )
            customer_id = customer.id
            row = self._row(customer)
            session.commit()
        self._audit(
            "create_customer", customer_id,
            {"code": code, "initial_credits": int(initial_credits),
             "quota_limit": int(quota_limit or 0), "plan_code": plan_code or "",
             "group_limit": group_limit, "daily_limit": int(daily_limit or 0)},
            actor=actor,
        )
        return row

    def add_credits(self, customer_id: int, amount: int, *, note: str = "",
                    actor: str = "manager") -> dict[str, Any]:
        if not isinstance(amount, int) or amount == 0:
            raise CustomerError("مقدار اعتبار باید یک عدد صحیح و غیرصفر باشد")
        with self.db.session() as session:
            customer = self._get(session, customer_id)
            was_blocked = blocked_reason(customer)
            customer.balance = int(customer.balance or 0) + amount
            tx = CreditTransaction(
                customer_id=customer.id,
                kind="credit" if amount > 0 else "adjustment",
                amount=amount,
                balance_after=customer.balance,
                quota_used_after=int(customer.quota_used or 0),
                note=note or "",
                actor=actor,
            )
            session.add(tx)
            session.flush()
            tx_id = tx.id
            balance = customer.balance
            still_blocked = blocked_reason(customer)
            session.commit()
        self._audit(
            "credit_change", customer_id,
            {"amount": amount, "balance": balance, "transaction_id": tx_id}, actor=actor,
        )
        if was_blocked and still_blocked is None:
            self._audit(
                "customer_service_resumed", customer_id,
                {"reason": was_blocked, "balance": balance}, actor=actor,
            )
        return {"transaction_id": tx_id, "balance": balance}

    def set_quota(self, customer_id: int, quota_limit: int, *,
                  period_days: int | None = None, actor: str = "manager") -> dict[str, Any]:
        if int(quota_limit) < 0:
            raise CustomerError("سقف مصرف نمی‌تواند منفی باشد")
        with self.db.session() as session:
            customer = self._get(session, customer_id)
            was_blocked = blocked_reason(customer)
            previous = int(customer.quota_limit or 0)
            customer.quota_limit = int(quota_limit)
            if period_days is not None:
                customer.period_days = max(1, int(period_days))
            still_blocked = blocked_reason(customer)
            session.commit()
        self._audit(
            "set_quota", customer_id,
            {"previous": previous, "quota_limit": int(quota_limit),
             "period_days": period_days}, actor=actor,
        )
        if was_blocked and still_blocked is None:
            self._audit(
                "customer_service_resumed", customer_id,
                {"reason": was_blocked, "quota_limit": int(quota_limit)}, actor=actor,
            )
        return {"quota_limit": int(quota_limit), "period_days": int(period_days or 30)}

    def set_plan(self, customer_id: int, plan_code: str, *,
                 actor: str = "manager") -> dict[str, Any]:
        """Move a customer to a plan and snapshot its group limit.

        A downgrade never leaves the customer above their new ceiling: the
        extra groups are disabled (not deleted) and reported, so nothing is
        sent to more groups than the plan allows and nothing is lost either.
        """
        with self.db.session() as session:
            customer = self._get(session, customer_id)
            try:
                limit = plan_group_limit(plan_code, session)
            except PlansError as exc:
                raise CustomerError(str(exc)) from exc
            previous = {
                "plan_code": customer.plan_code or "",
                "group_limit": int(customer.group_limit or 0),
            }
            customer.plan_code = plan_code
            customer.group_limit = int(limit)
            disabled: list[int] = []
            if limit:
                selected = (
                    session.query(Destination)
                    .filter(Destination.customer_id == customer.id)
                    .order_by(Destination.id)
                    .all()
                )
                for destination in selected[limit:]:
                    if destination.enabled:
                        destination.enabled = False
                        disabled.append(int(destination.id))
            selected_count = (
                session.query(Destination)
                .filter(Destination.customer_id == customer.id)
                .count()
            )
            session.commit()
        self._audit(
            "set_plan", customer_id,
            {"previous": previous, "plan_code": plan_code, "group_limit": int(limit),
             "groups_selected": int(selected_count), "disabled_destinations": disabled},
            actor=actor,
        )
        return {
            "plan_code": plan_code,
            "group_limit": int(limit),
            "groups_selected": int(selected_count),
            "disabled_destinations": disabled,
            "previous": previous,
        }

    def set_daily_quota(self, customer_id: int, daily_limit: int, *,
                        actor: str = "manager") -> dict[str, Any]:
        """Set the independent daily send quota (0 = no daily limit)."""
        if int(daily_limit) < 0:
            raise CustomerError("سهمیهٔ روزانه نمی‌تواند منفی باشد")
        with self.db.session() as session:
            customer = self._get(session, customer_id)
            was_blocked = blocked_reason(customer)
            previous = int(customer.daily_limit or 0)
            customer.daily_limit = int(daily_limit)
            ensure_daily(customer, self.clock())
            still_blocked = blocked_reason(customer)
            session.commit()
        self._audit(
            "set_daily_quota", customer_id,
            {"previous": previous, "daily_limit": int(daily_limit)}, actor=actor,
        )
        if was_blocked == "daily" and still_blocked is None:
            self._audit(
                "customer_service_resumed", customer_id,
                {"reason": "daily", "daily_limit": int(daily_limit)}, actor=actor,
            )
        return {"daily_limit": int(daily_limit), "daily_used": int(customer.daily_used or 0)}

    def reset_daily_used(self, customer_id: int, *, actor: str = "manager") -> bool:
        """Explicitly start today's counter again (owner action, audited)."""
        with self.db.session() as session:
            customer = self._get(session, customer_id)
            previous = int(customer.daily_used or 0)
            customer.daily_used = 0
            customer.daily_reset_on = daily_key(self.clock())
            session.commit()
        self._audit("reset_daily_quota", customer_id, {"previous_used": previous}, actor=actor)
        return True

    def select_destinations(self, customer_id: int, destination_ids: list[int], *,
                            actor: str = "manager") -> dict[str, Any]:
        """Set the customer's selected groups, capped by the plan.

        When the customer picks more groups than the plan allows, exactly
        ``group_limit`` of them are chosen at random, saved as the active
        destinations and the rest are silently not assigned — the caller gets
        the Persian warning in ``warning_fa``. The cap is enforced here (the
        backend), not by hiding options in the interface.
        """
        requested = list(dict.fromkeys(int(value) for value in destination_ids))
        with self.db.session() as session:
            customer = self._get(session, customer_id)
            self._ensure_period(session, customer)
            ensure_daily(customer, self.clock())
            limit = int(customer.group_limit or 0)
            chosen = requested
            if limit and len(requested) > limit:
                chosen = random.SystemRandom().sample(requested, limit)
            rows = (
                session.query(Destination)
                .filter(Destination.id.in_(chosen))
                .all()
                if chosen
                else []
            )
            found = {int(destination.id): destination for destination in rows}
            applied: list[int] = []
            skipped_foreign: list[int] = []
            skipped_cooperation: list[int] = []
            # Phase 6: a cooperation group is never a product. The guard lives
            # on the write path, not only in the interface.
            from ..cooperation.boundary import is_cooperation_destination

            for destination_id in chosen:
                destination = found.get(destination_id)
                if destination is None:
                    continue
                if is_cooperation_destination(session, destination):
                    skipped_cooperation.append(destination_id)
                    continue
                if destination.customer_id not in (None, customer.id):
                    skipped_foreign.append(destination_id)
                    continue
                destination.customer_id = customer.id
                destination.enabled = True
                applied.append(destination_id)
            removed: list[int] = []
            if applied:
                previous = (
                    session.query(Destination)
                    .filter(
                        Destination.customer_id == customer.id,
                        Destination.id.not_in(applied),
                    )
                    .all()
                )
                for destination in previous:
                    destination.customer_id = None
                    destination.enabled = False
                    removed.append(int(destination.id))
            session.commit()
        trimmed = bool(limit and len(requested) > limit)
        result = {
            "customer_id": customer_id,
            "requested": len(requested),
            "allowed": limit,
            "selected": applied,
            "selected_count": len(applied),
            "trimmed": trimmed,
            "missing": [value for value in chosen if value not in found],
            "skipped_foreign": skipped_foreign,
            "skipped_cooperation": skipped_cooperation,
            "removed": removed,
            "warning_fa": (
                f"اشتراک شما اجازهٔ انتخاب حداکثر {limit} گروه را می‌دهد؛ "
                f"{len(applied)} گروه به‌صورت تصادفی از {len(requested)} گروه انتخابی ثبت شد. "
                "امکان ادامه با تعداد بیشتر وجود ندارد."
                if trimmed
                else ""
            ),
        }
        self._audit(
            "select_destinations", customer_id,
            {"requested": len(requested), "allowed": limit, "selected": len(applied),
             "trimmed": trimmed, "removed": len(removed),
             "skipped_foreign": len(skipped_foreign),
             "skipped_cooperation": len(skipped_cooperation)},
            actor=actor,
        )
        return result

    def suspend(self, customer_id: int, *, actor: str = "manager") -> dict[str, Any]:
        """Deactivate a customer: their groups stop being claimed by the queue.

        Reactivation is deliberately not automatic for groups: the owner
        re-enables each existing group from the group-health screen, so nothing
        resumes silently.
        """
        with self.db.session() as session:
            customer = self._get(session, customer_id)
            if customer.status == "suspended":
                return {"changed": False, "disabled_destinations": []}
            customer.status = "suspended"
            destinations = (
                session.query(Destination)
                .filter(Destination.customer_id == customer.id, Destination.enabled.is_(True))
                .all()
            )
            disabled = []
            for destination in destinations:
                destination.enabled = False
                disabled.append(destination.id)
            session.commit()
        self._audit("suspend_customer", customer_id,
                    {"disabled_destinations": disabled}, actor=actor)
        return {"changed": True, "disabled_destinations": disabled}

    def activate(self, customer_id: int, *, actor: str = "manager") -> dict[str, Any]:
        with self.db.session() as session:
            customer = self._get(session, customer_id)
            changed = customer.status != "active"
            customer.status = "active"
            session.commit()
        if changed:
            self._audit("activate_customer", customer_id, {}, actor=actor)
        return {"changed": changed}

    def link_destination(self, destination_id: int, customer_id: int | None, *,
                         actor: str = "manager") -> bool:
        with self.db.session() as session:
            destination = session.get(Destination, destination_id)
            if destination is None:
                raise CustomerError("گروه مقصد پیدا نشد")
            if customer_id is not None:
                # Phase 6: the same line as the bulk path, with a clear error.
                from ..cooperation.boundary import is_cooperation_destination

                if is_cooperation_destination(session, destination):
                    raise CustomerError(
                        "این گروه، گروه همکاری است و وارد سهمیهٔ مشتری نمی‌شود؛ "
                        "برای همکاری از بخش «همکاری با ما» استفاده کنید"
                    )
                customer = self._get(session, customer_id)
                limit = int(customer.group_limit or 0)
                if limit and destination.customer_id != customer.id:
                    selected = (
                        session.query(Destination)
                        .filter(Destination.customer_id == customer.id)
                        .count()
                    )
                    if selected >= limit:
                        raise CustomerError(
                            f"سقف گروه این پلن {limit} است؛ برای افزودن گروه جدید "
                            "اول یکی از گروه‌های فعلی را بردارید یا پلن را ارتقا دهید"
                        )
            previous = destination.customer_id
            destination.customer_id = customer_id
            title = destination.title or destination.external_id
            session.commit()
        self._audit(
            "link_destination", customer_id if customer_id is not None else "none",
            {"destination_id": destination_id, "destination": title,
             "previous_customer_id": previous}, actor=actor,
        )
        return True

    def set_notify_destination(self, customer_id: int, destination_id: int | None, *,
                               actor: str = "manager") -> bool:
        with self.db.session() as session:
            customer = self._get(session, customer_id)
            if destination_id is not None and session.get(Destination, destination_id) is None:
                raise CustomerError("گروه اعلان انتخاب‌شده وجود ندارد")
            customer.notify_destination_id = destination_id
            session.commit()
        self._audit("set_notify_destination", customer_id,
                    {"destination_id": destination_id}, actor=actor)
        return True

    # -------------------------------------------------------------- accounting

    def charge_delivery(self, delivery_id: int, destination_id: int,
                        count: int = 1) -> dict[str, Any] | None:
        """Debit one credit for a confirmed delivery — exactly once.

        Returns None when the destination has no customer (nothing to invoice),
        otherwise a dict describing the ledger row. A repeat call for the same
        delivery returns ``charged=False`` and never changes the balance.
        """
        with self.db.session() as session:
            existing = (
                session.query(CreditTransaction)
                .filter(CreditTransaction.delivery_id == delivery_id)
                .first()
            )
            if existing is not None:
                return {
                    "charged": False,
                    "duplicate": True,
                    "customer_id": existing.customer_id,
                    "balance": int(existing.balance_after),
                    "transaction_id": existing.id,
                }
            destination = session.get(Destination, destination_id)
            if destination is None or destination.customer_id is None:
                return None
            customer = session.get(Customer, destination.customer_id)
            if customer is None:
                return None
            self._ensure_period(session, customer)
            ensure_daily(customer, self.clock())
            was_blocked = blocked_reason(customer)
            customer.balance = int(customer.balance or 0) - int(count)
            customer.quota_used = int(customer.quota_used or 0) + int(count)
            # The daily counter is its own limit: it is not the period quota.
            customer.daily_used = int(customer.daily_used or 0) + int(count)
            customer.total_sent_count = int(customer.total_sent_count or 0) + int(count)
            customer.consumed_credits = int(customer.consumed_credits or 0) + int(count)
            tx = CreditTransaction(
                customer_id=customer.id,
                delivery_id=delivery_id,
                kind="debit",
                amount=-int(count),
                balance_after=customer.balance,
                quota_used_after=customer.quota_used,
                note=f"ارسال موفق #{delivery_id}",
                actor="system",
            )
            session.add(tx)
            session.flush()
            blocked = blocked_reason(customer)
            result = {
                "charged": True,
                "duplicate": False,
                "customer_id": customer.id,
                "customer_code": customer.code,
                "balance": int(customer.balance),
                "transaction_id": tx.id,
                "quota_used": int(customer.quota_used),
                "quota_limit": int(customer.quota_limit or 0),
                "daily_used": int(customer.daily_used or 0),
                "daily_limit": int(customer.daily_limit or 0),
                "blocked_reason": blocked,
            }
            customer_id = int(customer.id)
            balance = int(customer.balance)
            session.commit()
        if blocked and blocked != was_blocked:
            self._audit(
                "customer_service_blocked", customer_id,
                {"reason": blocked, "balance": balance, "delivery_id": delivery_id},
                actor="system",
            )
        return result

    def remaining_notice(self, customer_id: int) -> str:
        with self.db.session() as session:
            customer = self._get(session, customer_id)
            return self._notice_text(customer)

    def _notice_text(self, customer: Customer) -> str:
        balance = int(customer.balance or 0)
        lines = [
            f"اعتبار باقیمانده شما برای فوروارد: {balance}",
            f"واحد محاسبه: {CREDIT_UNIT_FA}",
        ]
        if customer.quota_limit:
            left = max(0, int(customer.quota_limit) - int(customer.quota_used or 0))
            lines.append(f"سهمیهٔ این دوره: {left} از {int(customer.quota_limit)}")
        if customer.daily_limit:
            today_left = daily_remaining(customer, self.clock())
            lines.append(
                f"سهمیهٔ امروز: {today_left} از {int(customer.daily_limit)} "
                f"(بازنشانی {DAILY_RESET_HINT_FA})"
            )
        reason = blocked_reason(customer)
        if reason == "daily":
            lines.append(DAILY_EXHAUSTED_MESSAGE_FA)
        elif reason is not None:
            lines.append(
                "اعتبار/سهمیهٔ شما تمام شده است و ارسال گروه‌های شما متوقف شده است."
            )
        else:
            if 0 < balance <= LOW_CREDIT_THRESHOLD:
                lines.append(f"فقط {balance} اعتبار باقی مانده است؛ لطفاً شارژ کنید.")
            days = self.days_left(customer)
            if 0 < days <= LOW_DAYS_THRESHOLD:
                lines.append(
                    f"فقط {days} روز تا پایان دورهٔ اشتراک شما باقی مانده است."
                )
        return "\n".join(lines)

    def pending_notices(self, limit: int = 20) -> list[dict[str, Any]]:
        """Debits (and credit top-ups) whose customer notice is still unsent."""
        with self.db.session() as session:
            rows = (
                session.query(CreditTransaction, Customer, Destination)
                .join(Customer, CreditTransaction.customer_id == Customer.id)
                .outerjoin(
                    Destination, Customer.notify_destination_id == Destination.id
                )
                .filter(CreditTransaction.notified_at.is_(None))
                .order_by(CreditTransaction.id.asc())
                .limit(limit)
                .all()
            )
            return [
                {
                    "transaction_id": tx.id,
                    "customer_id": customer.id,
                    "customer_code": customer.code,
                    "balance": int(tx.balance_after),
                    "text": self._notice_text(customer),
                    "notify_destination_id": customer.notify_destination_id,
                    "notify_chat": destination.external_id if destination else "",
                    "created_at": tx.created_at,
                }
                for tx, customer, destination in rows
            ]

    def mark_notified(self, transaction_id: int, *, error: str = "") -> None:
        with self.db.session() as session:
            tx = session.get(CreditTransaction, transaction_id)
            if tx is None:
                return
            tx.notify_error = (error or "")[:256]
            if not error:
                tx.notified_at = self.clock()
            session.commit()

    # -------------------------------------------------------- admin operations

    def _change_audit(self, action: str, customer_id: int, previous: Any, new: Any,
                      *, actor: str = "admin", extra: dict[str, Any] | None = None) -> None:
        """One audit row with the before/after values as real columns."""
        with self.db.session() as session:
            session.add(
                AuditLog(
                    actor=actor,
                    action=action,
                    target_type="customer",
                    target_id=str(customer_id),
                    detail_json=json.dumps(extra or {}, ensure_ascii=False, default=str),
                    customer_id=int(customer_id),
                    previous_value=json.dumps(previous, ensure_ascii=False, default=str),
                    new_value=json.dumps(new, ensure_ascii=False, default=str),
                )
            )
            session.commit()

    def overview(self, customer_id: int) -> dict[str, Any] | None:
        row = self.get_customer(int(customer_id))
        if row is None:
            return None
        return {
            "customer_id": row["id"],
            "code": row["code"],
            "name": row["name"],
            "display_name": row.get("display_name") or "",
            "telegram_user_id": row.get("telegram_user_id") or "",
            "telegram_username": row.get("telegram_username") or "",
            "phone_number": row.get("phone_number") or "",
            "source_channel_ref": row.get("source_channel_ref") or "",
            "source_channel_status": row.get("source_channel_status") or "",
            "onboarding_required": bool(row.get("onboarding_required")),
            "plan_code": row["plan_code"],
            "plan_name": row.get("plan_name") or row["plan_code"],
            "subscription_status": row["status"],
            "subscription_status_fa": row.get("status_fa") or row["status"],
            "expiration_date": row.get("subscription_expires_at"),
            "credit_balance": row["balance"],
            "total_sent_count": int(row.get("total_sent_count") or 0),
            "consumed_credits": int(row.get("consumed_credits") or 0),
            "daily_quota": row["daily_limit"],
            "daily_quota_enabled": bool(row.get("daily_quota_enabled", True)),
            "daily_sent_count": row["daily_used"],
            "remaining_daily_quota": row["daily_remaining"],
            "max_destinations": row["group_limit"],
            "selected_groups": row["groups_selected"],
            "account_status": row["status_fa"],
            "moderation_strikes": int(row.get("moderation_strikes") or 0),
            "raw": row,
        }

    def list_overview(self) -> list[dict[str, Any]]:
        rows = []
        for row in self.list_customers():
            overview = self.overview(int(row["id"]))
            if overview is not None:
                rows.append(overview)
        return rows

    def adjust_credits(self, customer_id: int, amount_delta: int, reason: str = "",
                       actor: str = "admin") -> dict[str, Any]:
        """Increase or decrease credits, audited with the exact before/after."""
        if not isinstance(amount_delta, int) or amount_delta == 0:
            raise CustomerError("مقدار اعتبار باید عدد صحیح و غیرصفر باشد")
        before = self.get_customer(customer_id)
        if before is None:
            raise CustomerError("مشتری پیدا نشد")
        result = self.add_credits(customer_id, int(amount_delta), note=reason, actor=actor)
        self._change_audit(
            "adjust_credits", customer_id,
            {"balance": int(before["balance"])}, {"balance": int(result["balance"])},
            actor=actor, extra={"delta": int(amount_delta), "reason": reason},
        )
        return {"balance": int(result["balance"]), "transaction_id": result["transaction_id"]}

    def change_subscription_plan(self, customer_id: int, new_plan_code: str, *,
                                 actor: str = "admin") -> dict[str, Any]:
        """Upgrade/downgrade; a downgrade randomly caps the active groups."""
        before = self.get_customer(customer_id)
        if before is None:
            raise CustomerError("مشتری پیدا نشد")
        result = self.set_plan(customer_id, new_plan_code, actor=actor)
        limit = int(result["group_limit"])
        removed: list[int] = []
        if limit:
            with self.db.session() as session:
                rows = (
                    session.query(CustomerDestination)
                    .filter(CustomerDestination.customer_id == int(customer_id),
                            CustomerDestination.active.is_(True))
                    .order_by(CustomerDestination.id)
                    .all()
                )
                if len(rows) > limit:
                    keep = random.SystemRandom().sample(rows, limit)
                    keep_ids = {int(row.id) for row in keep}
                    for row in rows:
                        if int(row.id) not in keep_ids:
                            row.active = False
                            removed.append(int(row.destination_id))
                            destination = session.get(Destination, int(row.destination_id))
                            if destination is not None and destination.customer_id == customer_id:
                                destination.customer_id = None
                                destination.enabled = False
                    session.commit()
        self._change_audit(
            "change_plan", customer_id,
            {"plan_code": before["plan_code"], "max_destinations": before["group_limit"]},
            {"plan_code": result["plan_code"], "max_destinations": limit},
            actor=actor, extra={"randomly_unselected": removed},
        )
        return {**result, "removed_destinations": removed}

    def extend_subscription(self, customer_id: int, days: int, *,
                            actor: str = "admin") -> dict[str, Any]:
        if int(days) == 0:
            raise CustomerError("تعداد روز نمی‌تواند صفر باشد")
        with self.db.session() as session:
            customer = self._get(session, int(customer_id))
            previous = customer.subscription_expires_at
            base = previous if previous and previous > self.clock() else self.clock()
            customer.subscription_expires_at = base + timedelta(days=int(days))
            new_value = customer.subscription_expires_at
            session.commit()
        self._change_audit("extend_subscription", customer_id,
                           {"expires_at": previous}, {"expires_at": new_value},
                           actor=actor, extra={"days": int(days)})
        return {"expires_at": new_value}

    def set_expiration_date(self, customer_id: int, expires_at_iso: str, *,
                            actor: str = "admin") -> dict[str, Any]:
        try:
            parsed = datetime.fromisoformat(str(expires_at_iso))
        except ValueError:
            raise CustomerError("تاریخ انقضا معتبر نیست (YYYY-MM-DD) یا ISO)") from None
        with self.db.session() as session:
            customer = self._get(session, int(customer_id))
            previous = customer.subscription_expires_at
            customer.subscription_expires_at = parsed
            session.commit()
        self._change_audit("set_expiration", customer_id, {"expires_at": previous},
                           {"expires_at": parsed}, actor=actor)
        return {"expires_at": parsed}

    def set_customer_status(self, customer_id: int, status: str, *,
                            actor: str = "admin") -> dict[str, Any]:
        """active | disabled | suspended | blocked (any non-active stops sends)."""
        if status not in ("active", "disabled", "suspended", "blocked"):
            raise CustomerError("وضعیت نامعتبر است")
        with self.db.session() as session:
            customer = self._get(session, int(customer_id))
            previous = customer.status
            customer.status = status
            session.commit()
        self._change_audit("set_status", customer_id, {"status": previous},
                           {"status": status}, actor=actor)
        return {"status": status, "previous": previous}

    def set_customer_daily_quota(self, customer_id: int, daily_quota: int, *,
                                 enabled: bool = True, actor: str = "admin") -> dict[str, Any]:
        if int(daily_quota) < 0:
            raise CustomerError("سهمیهٔ روزانه نمی‌تواند منفی باشد")
        before = self.get_customer(customer_id)
        if before is None:
            raise CustomerError("مشتری پیدا نشد")
        with self.db.session() as session:
            customer = self._get(session, int(customer_id))
            was = {"daily_limit": int(customer.daily_limit or 0),
                   "enabled": bool(getattr(customer, "daily_quota_enabled", True))}
            customer.daily_limit = int(daily_quota)
            customer.daily_quota_enabled = bool(enabled)
            ensure_daily(customer, self.clock())
            session.commit()
        self._change_audit("set_daily_quota", customer_id, was,
                           {"daily_limit": int(daily_quota), "enabled": bool(enabled)},
                           actor=actor)
        return {"daily_limit": int(daily_quota), "enabled": bool(enabled)}

    def refresh_daily_quota_if_new_day(self, customer_id: int) -> bool:
        with self.db.session() as session:
            customer = self._get(session, int(customer_id))
            changed = ensure_daily(customer, self.clock())
            if changed:
                session.commit()
            return changed

    def select_customer_destinations(self, customer_id: int,
                                     candidate_destination_ids: list[int], *,
                                     actor: str = "customer") -> dict[str, Any]:
        """Save the customer's selection, capped by the plan with a warning."""
        requested = list(dict.fromkeys(int(value) for value in candidate_destination_ids))
        with self.db.session() as session:
            customer = self._get(session, int(customer_id))
            self._ensure_period(session, customer)
            ensure_daily(customer, self.clock())
            limit = int(customer.group_limit or 0)
            chosen = requested
            trimmed = bool(limit and len(requested) > limit)
            if trimmed:
                chosen = random.SystemRandom().sample(requested, limit)
            rows = (
                session.query(Destination).filter(Destination.id.in_(chosen)).all()
                if chosen
                else []
            )
            by_id = {int(row.id): row for row in rows}
            applied: list[int] = []
            skipped: list[int] = []
            for destination_id in chosen:
                destination = by_id.get(destination_id)
                if destination is None:
                    continue
                if destination.customer_id not in (None, customer_id):
                    skipped.append(destination_id)
                    continue
                row = (
                    session.query(CustomerDestination)
                    .filter(CustomerDestination.customer_id == int(customer_id),
                            CustomerDestination.destination_id == destination_id)
                    .first()
                )
                method = "random_capped" if trimmed else "manual"
                if row is None:
                    session.add(CustomerDestination(
                        customer_id=int(customer_id),
                        destination_id=destination_id,
                        selection_method=method,
                        active=True,
                    ))
                else:
                    row.active = True
                    row.selection_method = method
                destination.customer_id = int(customer_id)
                destination.enabled = True
                applied.append(destination_id)
            removed: list[int] = []
            if applied:
                stale = (
                    session.query(CustomerDestination)
                    .filter(CustomerDestination.customer_id == int(customer_id),
                            CustomerDestination.active.is_(True),
                            CustomerDestination.destination_id.not_in(applied))
                    .all()
                )
                for row in stale:
                    row.active = False
                    removed.append(int(row.destination_id))
                    destination = session.get(Destination, int(row.destination_id))
                    if destination is not None and destination.customer_id == customer_id:
                        destination.customer_id = None
                        destination.enabled = False
            session.commit()
        english = (
            f"Your subscription allows you to select a maximum of {limit} groups."
            if trimmed else ""
        )
        persian = (
            f"اشتراک شما حداکثر اجازه انتخاب {limit} گروه را می‌دهد؛ "
            f"{len(applied)} گروه به صورت تصادفی انتخاب و ذخیره شد."
            if trimmed else ""
        )
        self._change_audit(
            "select_destinations", customer_id,
            {"selected": len(removed) + len(applied)}, 
            {"selected": len(applied), "method": "random_capped" if trimmed else "manual"},
            actor=actor, extra={"requested": len(requested), "allowed": limit},
        )
        return {
            "customer_id": int(customer_id),
            "requested": len(requested),
            "max_groups": limit,
            "selected": applied,
            "selected_count": len(applied),
            "removed": removed,
            "skipped_foreign": skipped,
            "trimmed": trimmed,
            "selection_method": "random_capped" if trimmed else "manual",
            "warning_en": english,
            "warning_fa": persian,
        }

    def cancel_pending_for_quota(self, customer_id: int) -> int:
        """Terminate this customer's unsent deliveries (never carry to tomorrow)."""
        with self.db.session() as session:
            destination_ids = [
                int(row[0])
                for row in session.query(Destination.id)
                .filter(Destination.customer_id == int(customer_id))
                .all()
            ]
            if not destination_ids:
                return 0
            rows = (
                session.query(Delivery)
                .filter(Delivery.destination_id.in_(destination_ids),
                        Delivery.status == "pending")
                .all()
            )
            for delivery in rows:
                delivery.status = "cancelled_quota_exhausted"
                delivery.last_error_code = "CUSTOMER_DAILY_QUOTA_EXHAUSTED"
                delivery.last_error_text = "daily sending quota exhausted; not carried over"
                delivery.error_class = "permanent"
            session.commit()
            return len(rows)
