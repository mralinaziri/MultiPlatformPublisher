from __future__ import annotations

import pytest

from mpp.hybrid import commands
from mpp.hybrid.commands import CommandError


class FakeCustomers:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def suspend(self, customer_id: int, *, actor: str = "") -> dict:
        self.calls.append(("suspend", customer_id, actor))
        return {"disabled_destinations": []}

    def activate(self, customer_id: int, *, actor: str = "") -> dict:
        self.calls.append(("activate", customer_id, actor))
        return {}

    def extend_subscription(self, customer_id: int, days: int, *, actor: str = "") -> None:
        self.calls.append(("extend", customer_id, days, actor))

    def set_display_name(self, customer_id: int, name: str, *, actor: str = "") -> None:
        self.calls.append(("name", customer_id, name, actor))


class FakePlans:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def save(self, code: str, *, actor: str = "", **fields) -> dict:
        self.calls.append((code, actor, fields))
        return {"code": code, **fields}


class FakePayments:
    def __init__(self, customer=None, receipt=None) -> None:
        self.customer = customer
        self.receipt = receipt
        self.decisions: list[tuple] = []
        self.saved: dict | None = None

    def find_customer(self, telegram_user_id):
        return self.customer

    def pending_for_customer(self, customer_id):
        return self.receipt

    def decide(self, receipt_id: int, *, approve: bool, actor: str = "") -> dict:
        self.decisions.append((receipt_id, approve, actor))
        return {"changed": True}

    def save_settings(self, *, card_number, card_owner, instructions, actor) -> dict:
        self.saved = {
            "card_number": card_number,
            "card_owner": card_owner,
            "instructions": instructions,
        }
        return self.saved


class FakeApp:
    def __init__(self, customer=None, receipt=None) -> None:
        self.customers = FakeCustomers()
        self.plans = FakePlans()
        self.payments = FakePayments(customer, receipt)


def test_customer_suspend_and_activate_reach_the_local_service():
    app = FakeApp(customer={"id": 12})
    assert commands.apply(
        app, {"action": "customer_status", "telegram_user_id": "555", "status": "suspended"}
    )["status"] == "suspended"
    commands.apply(
        app, {"action": "customer_status", "telegram_user_id": "555", "status": "active"}
    )
    assert app.customers.calls == [
        ("suspend", 12, "cloud-admin"),
        ("activate", 12, "cloud-admin"),
    ]


def test_extend_rejects_an_out_of_range_day_count():
    app = FakeApp(customer={"id": 3})
    with pytest.raises(CommandError):
        commands.apply(app, {"action": "customer_extend", "telegram_user_id": "1", "days": 0})
    with pytest.raises(CommandError):
        commands.apply(app, {"action": "customer_extend", "telegram_user_id": "1", "days": 4000})


def test_a_command_for_an_unknown_customer_fails_loudly():
    app = FakeApp(customer=None)
    with pytest.raises(CommandError, match="no local customer"):
        commands.apply(
            app, {"action": "customer_status", "telegram_user_id": "1", "status": "active"}
        )


def test_plan_save_passes_only_the_fields_that_arrived():
    app = FakeApp()
    commands.apply(app, {"action": "plan_save", "code": "p1", "price_toman": 300000})
    assert app.plans.calls == [("p1", "cloud-admin", {"price_toman": 300000})]
    with pytest.raises(CommandError):
        commands.apply(app, {"action": "plan_save", "code": "p1"})


def test_payment_settings_need_a_card_and_an_owner():
    app = FakeApp()
    with pytest.raises(CommandError):
        commands.apply(app, {"action": "payments_save", "card_number": "6104"})
    commands.apply(
        app,
        {
            "action": "payments_save",
            "card_number": "6104337380460277",
            "card_owner": "علی",
            "instructions": "بعد از واریز رسید بفرست",
        },
    )
    assert app.payments.saved["card_owner"] == "علی"


def test_receipt_decision_uses_the_pending_receipt_of_that_customer():
    app = FakeApp(customer={"id": 7}, receipt={"id": 41})
    result = commands.apply(
        app,
        {"action": "receipt_decide", "telegram_user_id": "900", "approve": True},
    )
    assert result == {"receipt_id": 41, "approve": True, "changed": True}
    assert app.payments.decisions == [(41, True, "cloud-admin")]


def test_receipt_decision_without_a_pending_receipt_is_reported():
    app = FakeApp(customer={"id": 7}, receipt=None)
    with pytest.raises(CommandError, match="no pending receipt"):
        commands.apply(
            app, {"action": "receipt_decide", "telegram_user_id": "900", "approve": False}
        )


def test_unknown_action_is_refused():
    with pytest.raises(CommandError, match="unknown admin action"):
        commands.apply(FakeApp(), {"action": "drop_database"})
