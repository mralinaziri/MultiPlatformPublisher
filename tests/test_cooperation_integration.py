"""Phase 6: the line between cooperation groups and customer accounts.

All numbers come from the real tables of a temporary database. No network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from mpp.app import App
from mpp.cooperation import boundary
from mpp.cooperation.integration import CustomerIntegration
from mpp.customers import CustomerError
from mpp.database.models import (
    Account,
    CreditTransaction,
    Customer,
    Delivery,
    Destination,
    Helper,
    HelperTask,
)
from mpp.membership_center import membership_payload


class AllVerified:
    """Bot API stand-in: every bot is inside, no network."""

    def __init__(self) -> None:
        self.calls = 0

    def verify_bot(self, external_id, bot):
        self.calls += 1
        return {
            "status": "verified", "error": "", "error_code": "",
            "retry_after": None, "token_invalid": False, "admin": False,
        }


def _bot(app, name: str = "p6bot", user_id: str = "660001") -> int:
    app.bots.add(
        name, f"12345:AA{name}bbCCddEEffGG",
        actor="test",
        verification={"ok": True, "username": name, "id": user_id},
    )
    app.cooperation.sync_bots()
    return next(
        row["id"] for row in app.cooperation.list_bots() if row["username"] == name
    )


def _coop_group(app, title: str = "Coop P6", chat: str = "-1008001",
                link: str = "+p6link") -> int:
    app.import_cooperation_groups(f"{title} | {chat} | https://t.me/{link}")
    return next(
        row["id"] for row in app.cooperation.list_groups()
        if row["external_id"] == chat
    )


def _destination(app, external_id: str, *, helper_pool: bool = False,
                 customer_id: int | None = None) -> int:
    with app.db.session() as session:
        account = session.query(Account).filter(Account.platform == "mock").first()
        row = Destination(
            platform="mock", external_id=external_id, title=external_id,
            kind="group", assigned_account_id=account.id, enabled=True,
            helper_pool=helper_pool, customer_id=customer_id,
        )
        session.add(row)
        session.commit()
        return int(row.id)


def _customer(app, code: str = "p6-1", credits: int = 100) -> int:
    row = app.customers.create_customer(code, display_name=code,
                                        initial_credits=credits)
    return int(row["id"])


@pytest.fixture
def coop(app):
    app.cooperation.set_setting("request_cooldown_seconds", 0, actor="test")
    app.cooperation.set_setting("scan_budget_per_minute", 6000, actor="test")
    app.cooperation.set_setting("bots_per_task", 2, actor="test")
    app.cooperation.set_setting("task_timeout_minutes", 60, actor="test")
    app.cooperation.matrix.sleep = lambda _seconds: None
    app.cooperation.matrix.verifier = AllVerified()
    return app


# ------------------------------------------------------------------- boundary


def test_a_clean_database_reports_no_crossing(coop):
    app = coop
    _coop_group(app)
    _destination(app, "@normal-channel")
    report = boundary.separation_report(app.db)
    assert report["coop_groups"] == 1
    assert report["coop_in_domain"] == 1
    assert report["customer_owned_destinations"] == 0
    assert report["violations"] == 0
    assert report["clean"] is True
    assert report["violation_destination_ids"] == []


def test_the_report_names_a_row_that_crossed_the_line(coop):
    app = coop
    group = _coop_group(app)
    customer_id = _customer(app)
    # A row that is both a cooperation group and a customer-owned destination.
    with app.db.session() as session:
        coop_row = session.get(boundary.CooperationGroup, group)
        destination = Destination(
            platform="mock", external_id=coop_row.external_id, title="crossed",
            kind="group", customer_id=customer_id, enabled=True, helper_pool=False,
        )
        session.add(destination)
        session.commit()
        destination_id = int(destination.id)
    report = boundary.separation_report(app.db)
    assert report["clean"] is False
    assert report["violations"] == 1
    assert report["violation_destination_ids"] == [destination_id]


def test_the_helper_pool_is_a_cooperation_group_not_a_product(coop):
    app = coop
    pooled = _destination(app, "@pool-legacy", helper_pool=True)
    plain = _destination(app, "@plain")
    with app.db.session() as session:
        assert boundary.is_cooperation_destination(
            session, session.get(Destination, pooled)
        ) is True
        assert boundary.is_cooperation_destination(
            session, session.get(Destination, plain)
        ) is False


# ---------------------------------------------------------- write-path guards


def test_bulk_selection_refuses_a_cooperation_group(coop):
    app = coop
    _coop_group(app)
    coop_dest = _destination(app, "-1008001")  # same chat id as the coop group
    plain = _destination(app, "@product-group")
    customer_id = _customer(app)
    app.customers.set_quota(customer_id, 5, actor="test")
    result = app.customers.select_destinations(
        customer_id, [coop_dest, plain], actor="test"
    )
    assert result["selected"] == [plain]
    assert result["skipped_cooperation"] == [coop_dest]
    with app.db.session() as session:
        assert session.get(Destination, coop_dest).customer_id is None
        assert session.get(Destination, plain).customer_id == customer_id


def test_single_link_refuses_a_cooperation_group(coop):
    app = coop
    _coop_group(app)
    coop_dest = _destination(app, "-1008001")
    customer_id = _customer(app)
    with pytest.raises(CustomerError):
        app.customers.link_destination(coop_dest, customer_id, actor="test")
    with app.db.session() as session:
        assert session.get(Destination, coop_dest).customer_id is None


def test_a_product_group_still_links_exactly_as_before(coop):
    app = coop
    plain = _destination(app, "@product-group")
    customer_id = _customer(app)
    assert app.customers.link_destination(plain, customer_id, actor="test") is True
    with app.db.session() as session:
        assert session.get(Destination, plain).customer_id == customer_id


# ----------------------------------------------------- legacy tables are frozen


def test_legacy_helpers_and_tasks_are_never_written(coop):
    app = coop
    with app.db.session() as session:
        before = (
            session.query(Helper).count(),
            session.query(HelperTask).count(),
        )
    group = _coop_group(app)
    _bot(app)
    helper = app.cooperation.register_helper("660009", full_name="داوطلب")
    outcome = app.cooperation.request_task("660009")
    assert outcome["state"] == "task"
    app.cooperation.scan_group(group, source="test")
    assert app.cooperation_reconciler.reconcile()["groups"] == 1
    assert helper["id"]
    with app.db.session() as session:
        after = (
            session.query(Helper).count(),
            session.query(HelperTask).count(),
        )
    assert after == before


def test_no_cooperation_module_writes_a_legacy_table():
    root = Path(__file__).resolve().parents[1] / "mpp" / "cooperation"
    # Writes to the frozen legacy tables: SQL text or an ORM constructor of the
    # *legacy* class (``CooperationHelper`` must not match).
    forbidden = (
        r"INSERT\s+INTO\s+helpers\b", r"UPDATE\s+helpers\b",
        r"DELETE\s+FROM\s+helpers\b", r"INSERT\s+INTO\s+helper_tasks\b",
        r"UPDATE\s+helper_tasks\b", r"DELETE\s+FROM\s+helper_tasks\b",
        r"(?<![A-Za-z_])HelperTask\(", r"(?<![A-Za-z_])Helper\(",
        r"session\.add\(\s*Helper",
    )
    import re

    offenders = []
    for path in sorted(root.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for pattern in forbidden:
            if re.search(pattern, text):
                offenders.append(f"{path.name}: {pattern}")
    assert offenders == []


# ----------------------------------------------------------------- integration


def test_snapshot_reports_real_numbers_and_a_clean_line(coop):
    app = coop
    group = _coop_group(app)
    _bot(app)
    customer_id = _customer(app)
    app.customers.set_quota(customer_id, 10, actor="test")
    plain = _destination(app, "@own", customer_id=customer_id)
    assert plain
    with app.db.session() as session:
        session.get(Customer, customer_id).quota_used = 3
        session.get(Customer, customer_id).telegram_user_id = "660009"
        session.commit()
    app.cooperation.register_helper("660009", full_name="مشتری همکار")
    app.cooperation.scan_group(group, source="test")
    snapshot = CustomerIntegration(app).snapshot()
    customers = snapshot["customers"]
    assert customers["total"] == 1
    assert customers["active"] == 1
    assert customers["quota_used"] == 3
    assert customers["quota_limit"] == 10
    assert snapshot["cooperation"]["domain_groups"] == 1
    assert snapshot["cooperation"]["active_helpers"] == 1
    assert snapshot["links"]["both"] == 1
    assert snapshot["separation"]["violations"] == 0
    assert snapshot["separation"]["clean"] is True
    assert snapshot["stops"]["cooperation_stop"] is False
    assert snapshot["stops"]["forwarding_paused"] is False


def test_the_two_stop_switches_do_not_touch_each_other(coop):
    app = coop
    _coop_group(app)
    _bot(app)
    app.cooperation.register_helper("660009")
    app.cooperation.set_setting("auto_reassign", True, actor="test")
    integration = CustomerIntegration(app)

    app.cooperation_queue.set_emergency_stop(True, actor="owner")
    assert integration.stops()["cooperation_stop"] is True
    assert app.is_forwarding_paused() is False

    app.cooperation_queue.set_emergency_stop(False, actor="owner")
    app.pause_forwarding(actor="owner")
    state = integration.stops()
    assert state["forwarding_paused"] is True
    assert state["cooperation_stop"] is False
    # Cooperation work is still possible while forwarding is paused.
    queued = app.cooperation.request_task("660010")
    assert queued["state"] != "stopped"


def test_customer_money_and_credits_are_untouched_by_cooperation(coop):
    app = coop
    group = _coop_group(app)
    _bot(app)
    customer_id = _customer(app, credits=100)
    with app.db.session() as session:
        transactions_before = session.query(CreditTransaction).count()
    app.cooperation.register_helper("660009", full_name="داوطلب")
    app.cooperation.request_task("660009")
    app.cooperation.scan_group(group, source="test")
    with app.db.session() as session:
        customer = session.get(Customer, customer_id)
        assert customer.balance == 100
        assert customer.quota_used == 0
        # The setup above paid in 100 credits; cooperation adds nothing.
        assert session.query(CreditTransaction).count() == transactions_before
        assert session.query(Delivery).count() == 0


# ------------------------------------------------------------------ persistence


def test_every_row_and_setting_survives_a_restart(app, config):
    group = _coop_group(app)
    _bot(app)
    app.cooperation.register_helper("660009", full_name="ماندگار")
    app.cooperation.set_setting("task_timeout_minutes", 45, actor="test")
    app.customers.create_customer("p6-restart", display_name="restart",
                                  initial_credits=25)
    app.pause_forwarding(actor="test")
    counts_before = _counts(app)
    app.close()

    second = App(config, configure_logs=False)
    try:
        counts_after = _counts(second)
        assert counts_after == counts_before
        assert second.cooperation.setting("task_timeout_minutes") == 45
        assert second.is_forwarding_paused() is True
        with second.db.session() as session:
            row = session.get(boundary.CooperationGroup, group)
            assert row is not None and row.status
    finally:
        second.close()


def _counts(application) -> dict[str, int]:
    tables = {
        "groups": "coop_groups",
        "helpers": "coop_helpers",
        "tasks": "coop_tasks",
        "customers": "customers",
        "destinations": "destinations",
    }
    with application.db.session() as session:
        from sqlalchemy import text

        return {
            name: int(session.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar() or 0)
            for name, table in tables.items()
        }


# ------------------------------------------------------------------- the panel


def test_the_panel_exposes_the_integration_view(coop):
    app = coop
    _coop_group(app)
    _customer(app)
    payload = membership_payload(app, {"view": ["integration"]})
    assert payload["view"] == "integration"
    assert payload["customers"]["total"] == 1
    assert payload["separation"]["clean"] is True
    assert payload["stops"]["independent"] is True


def test_the_page_shows_the_integration_card():
    from mpp.dashboard import HTML

    assert 'id="mccIntegrationBody"' in HTML
    assert "/api/membership?view=integration" in HTML
