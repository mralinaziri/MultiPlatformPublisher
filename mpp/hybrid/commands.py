"""Owner commands that arrive from the cloud admin panel.

The panel is answered by the Worker, but the Windows database is the source of
truth. Every write it makes is queued as an ``admin_command`` job; this module
applies that job to the local database with the same services the in-process
panel calls, so both panels converge on one record.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

log = logging.getLogger(__name__)


class CommandError(RuntimeError):
    """A cloud command that cannot be applied locally (reported, not retried)."""


def _text(value: Any, limit: int = 256) -> str:
    return str(value or "").strip()[:limit]


def _int(value: Any, *, field: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise CommandError(f"{field} must be a whole number") from exc


def _customer(app, telegram_user_id: Any) -> dict[str, Any]:
    value = _text(telegram_user_id, 64)
    if not value.isdigit():
        raise CommandError("telegram_user_id is missing")
    customer = app.payments.find_customer(value)
    if not customer:
        raise CommandError(f"no local customer for telegram id {value}")
    return customer


def _customer_id(customer: dict[str, Any]) -> int:
    customer_id = int(customer.get("id") or 0)
    if not customer_id:
        raise CommandError("the local customer row has no id")
    return customer_id


def customer_status(app, payload: dict[str, Any]) -> dict[str, Any]:
    customer = _customer(app, payload.get("telegram_user_id"))
    status = _text(payload.get("status"), 16).lower()
    customer_id = _customer_id(customer)
    if status == "suspended":
        result = app.customers.suspend(customer_id, actor="cloud-admin")
        return {"customer_id": customer_id, "status": "suspended", "result": result}
    if status == "active":
        app.customers.activate(customer_id, actor="cloud-admin")
        return {"customer_id": customer_id, "status": "active"}
    raise CommandError(f"unknown status: {status or '<empty>'}")


def customer_extend(app, payload: dict[str, Any]) -> dict[str, Any]:
    customer = _customer(app, payload.get("telegram_user_id"))
    days = _int(payload.get("days"), field="days")
    if not 1 <= days <= 3650:
        raise CommandError("days must be between 1 and 3650")
    customer_id = _customer_id(customer)
    app.customers.extend_subscription(customer_id, days, actor="cloud-admin")
    return {"customer_id": customer_id, "days": days}


def customer_name(app, payload: dict[str, Any]) -> dict[str, Any]:
    customer = _customer(app, payload.get("telegram_user_id"))
    name = _text(payload.get("display_name"), 120)
    if not name:
        raise CommandError("display_name is empty")
    customer_id = _customer_id(customer)
    app.customers.set_display_name(customer_id, name, actor="cloud-admin")
    return {"customer_id": customer_id, "display_name": name}


def plan_save(app, payload: dict[str, Any]) -> dict[str, Any]:
    code = _text(payload.get("code"), 32)
    if not code:
        raise CommandError("plan code is missing")
    fields: dict[str, Any] = {}
    for key in ("price_toman", "duration_days"):
        if payload.get(key) is not None:
            fields[key] = _int(payload.get(key), field=key)
    if payload.get("active") is not None:
        fields["active"] = bool(payload.get("active"))
    if not fields:
        raise CommandError("nothing to change on the plan")
    app.plans.save(code, actor="cloud-admin", **fields)
    return {"code": code, **fields}


def payments_save(app, payload: dict[str, Any]) -> dict[str, Any]:
    card_number = _text(payload.get("card_number"), 32)
    card_owner = _text(payload.get("card_owner"), 120)
    if not card_number or not card_owner:
        raise CommandError("card number and owner are required")
    settings = app.payments.save_settings(
        card_number=card_number,
        card_owner=card_owner,
        instructions=_text(payload.get("instructions"), 512),
        actor="cloud-admin",
    )
    return {"card_number": settings.get("card_number", "")}


def receipt_decide(app, payload: dict[str, Any]) -> dict[str, Any]:
    customer = _customer(app, payload.get("telegram_user_id"))
    customer_id = _customer_id(customer)
    receipt = app.payments.pending_for_customer(customer_id)
    if not receipt:
        raise CommandError(
            f"no pending receipt for customer {customer_id}; "
            "it may already have been decided"
        )
    approve = bool(payload.get("approve"))
    result = app.payments.decide(
        int(receipt["id"]), approve=approve, actor="cloud-admin"
    )
    return {
        "receipt_id": int(receipt["id"]),
        "approve": approve,
        "changed": bool(result.get("changed")),
    }


ACTIONS: dict[str, Callable[[Any, dict[str, Any]], dict[str, Any]]] = {
    "customer_status": customer_status,
    "customer_extend": customer_extend,
    "customer_name": customer_name,
    "plan_save": plan_save,
    "payments_save": payments_save,
    "receipt_decide": receipt_decide,
}


def apply(app, payload: dict[str, Any]) -> dict[str, Any]:
    """Run one command. Raising is safe: the job is recorded as failed."""
    action = _text(payload.get("action"), 40)
    handler = ACTIONS.get(action)
    if handler is None:
        raise CommandError(f"unknown admin action: {action or '<empty>'}")
    return handler(app, payload)
