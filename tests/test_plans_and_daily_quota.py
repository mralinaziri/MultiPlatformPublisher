"""Plan group limits (section 8) and the daily quota (sections 12-13).

The rules pinned here are the owner's product rules, enforced by the backend:

* a plan carries a configurable ceiling on selected destination groups;
* selecting more groups than the plan allows saves a random subset exactly as
  large as the ceiling, with a clear warning and no "continue anyway" path;
* every customer has an independent daily quota that stops sending, never
  carries unsent work to the next day, cannot be reset by restarting (the day
  lives in the database) and resets on its own at the local day boundary.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from mpp.core import Route
from mpp.customers import CustomerError
from mpp.customers.gate import (
    blocked_reason,
    customer_error_code,
    daily_key,
    ensure_daily,
)
from mpp.database import Account, Customer, Delivery, Destination
from tests.conftest import ingest


def _mock_account_id(app) -> int:
    with app.db.session() as session:
        return int(session.query(Account).filter(Account.platform == "mock").first().id)


def _destinations(app, count: int) -> list[int]:
    """Create `count` mock destination groups and return their ids."""
    account_id = _mock_account_id(app)
    created: list[int] = []
    with app.db.session() as session:
        for index in range(count):
            external = f"@plan-group-{index}"
            destination = (
                session.query(Destination)
                .filter(Destination.external_id == external)
                .first()
            )
            if destination is None:
                destination = Destination(
                    platform="mock",
                    external_id=external,
                    title=external,
                    kind="group",
                    assigned_account_id=account_id,
                    enabled=True,
                )
                session.add(destination)
            session.commit()
            created.append(int(destination.id))
    return created


def _customer(app, code: str, **kwargs) -> int:
    return int(app.customers.create_customer(code, display_name=code, **kwargs)["id"])


def _enqueue(app, source_id: int, destination_id: int, suffix: str) -> int:
    result = ingest(app, source_id, text=f"پیام {suffix}", suffix=suffix)
    app.queue.enqueue(result.message_id, [Route(destination_id, "channel_post")])
    with app.db.session() as session:
        delivery = (
            session.query(Delivery)
            .filter(
                Delivery.destination_id == destination_id,
                Delivery.status == "pending",
            )
            .order_by(Delivery.id.desc())
            .first()
        )
        return int(delivery.id)


def _set_customer(app, customer_id: int, **values) -> None:
    with app.db.session() as session:
        customer = session.get(Customer, customer_id)
        for key, value in values.items():
            setattr(customer, key, value)
        session.commit()


# ------------------------------------------------------------------ plan limits


def test_default_plans_are_seeded_and_editable(app):
    plans = {plan["code"]: plan for plan in app.plans.list_plans()}
    assert plans["basic"]["group_limit"] == 30
    assert plans["plus"]["group_limit"] == 40
    assert plans["pro"]["group_limit"] == 50

    updated = app.plans.save("basic", name="پایهٔ اقتصادی", group_limit=25)
    assert updated["group_limit"] == 25
    assert app.plans.get("basic")["group_limit"] == 25
    assert app.plans.get("basic")["name"] == "پایهٔ اقتصادی"


def test_plan_catalog_has_one_three_and_six_month_tiers(app):
    plans = {plan["code"]: plan for plan in app.plans.list_plans()}
    assert plans["basic"]["price_toman"] == 4_000_000
    assert plans["plus"]["price_toman"] == 4_500_000
    assert plans["pro"]["price_toman"] == 5_000_000
    assert plans["unlimited"]["price_toman"] == 6_000_000
    for code in ("basic", "plus", "pro", "unlimited"):
        assert plans[code]["duration_days"] == 30

    assert (plans["basic-3m"]["price_toman"], plans["basic-3m"]["duration_days"]) == (
        10_000_000, 90,
    )
    assert (plans["plus-3m"]["price_toman"], plans["plus-3m"]["duration_days"]) == (
        11_000_000, 90,
    )
    assert (plans["pro-3m"]["price_toman"], plans["pro-3m"]["duration_days"]) == (
        12_000_000, 90,
    )
    assert (
        plans["unlimited-3m"]["price_toman"],
        plans["unlimited-3m"]["duration_days"],
    ) == (15_000_000, 90)
    assert (plans["basic-6m"]["price_toman"], plans["basic-6m"]["duration_days"]) == (
        18_000_000, 180,
    )
    assert (plans["plus-6m"]["price_toman"], plans["plus-6m"]["duration_days"]) == (
        20_000_000, 180,
    )
    assert (plans["pro-6m"]["price_toman"], plans["pro-6m"]["duration_days"]) == (
        22_000_000, 180,
    )
    assert (
        plans["unlimited-6m"]["price_toman"],
        plans["unlimited-6m"]["duration_days"],
    ) == (27_000_000, 180)

    # Every duration of a tier keeps that tier's group ceiling.
    assert plans["basic"]["group_limit"] == plans["basic-6m"]["group_limit"] == 30
    assert plans["plus-3m"]["group_limit"] == 40
    assert plans["unlimited-3m"]["group_limit"] == 0


def test_upgrade_adds_duration_tiers_without_overwriting_owner_prices(tmp_path):
    from sqlalchemy import create_engine, text

    from mpp.database.migrations import _plan_duration_prices

    engine = create_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE subscription_plans (id INTEGER PRIMARY KEY, "
                "code VARCHAR(32), name VARCHAR(128), group_limit INTEGER, "
                "price_toman INTEGER, active BOOLEAN, note TEXT, "
                "duration_days INTEGER, created_at DATETIME, updated_at DATETIME)"
            )
        )
        for code, name, price in (
            ("basic", "پایه", 150_000),
            ("pro", "ویژه", 900_000),
        ):
            conn.execute(
                text(
                    "INSERT INTO subscription_plans "
                    "(code, name, group_limit, price_toman, active) "
                    "VALUES (:code, :name, 30, :price, 1)"
                ),
                {"code": code, "name": name, "price": price},
            )
    with engine.begin() as conn:
        _plan_duration_prices(conn)
        rows = {
            row[0]: (int(row[1]), int(row[2]))
            for row in conn.execute(
                text(
                    "SELECT code, price_toman, duration_days "
                    "FROM subscription_plans"
                )
            )
        }
    engine.dispose()

    assert rows["basic"][0] == 4_000_000  # the old seeded price is replaced
    assert rows["basic"][1] == 30
    assert rows["pro"][0] == 900_000  # an owner-entered price is kept
    assert rows["basic-3m"] == (10_000_000, 90)
    assert rows["unlimited-6m"] == (27_000_000, 180)


def test_set_plan_snapshots_the_group_limit(app):
    customer_id = _customer(app, "plan-1")
    result = app.customers.set_plan(customer_id, "basic")
    assert result["group_limit"] == 30

    row = app.customers.get_customer(customer_id)
    assert row["plan_code"] == "basic"
    assert row["group_limit"] == 30
    assert row["group_limit_fa"] == "30"


def test_unknown_plan_is_refused(app):
    customer_id = _customer(app, "plan-unknown")
    with pytest.raises(CustomerError):
        app.customers.set_plan(customer_id, "no-such-plan")


def test_downgrade_disables_groups_above_the_new_ceiling(app):
    app.plans.save("mini", name="مینی", group_limit=2)
    customer_id = _customer(app, "downgrade", plan_code="basic")
    destinations = _destinations(app, 5)
    selected = app.customers.select_destinations(customer_id, destinations)
    assert selected["selected_count"] == 5

    result = app.customers.set_plan(customer_id, "mini")
    assert result["group_limit"] == 2
    assert result["groups_selected"] == 5
    assert len(result["disabled_destinations"]) == 3
    with app.db.session() as session:
        enabled = (
            session.query(Destination)
            .filter(Destination.customer_id == customer_id, Destination.enabled.is_(True))
            .count()
        )
    assert enabled == 2


def test_group_selection_over_the_plan_limit_keeps_a_random_subset(app):
    app.plans.save("small", name="کوچک", group_limit=3)
    customer_id = _customer(app, "over-limit", plan_code="small")
    destinations = _destinations(app, 10)

    result = app.customers.select_destinations(customer_id, destinations)

    assert result["requested"] == 10
    assert result["allowed"] == 3
    assert result["trimmed"] is True
    assert result["selected_count"] == 3
    assert set(result["selected"]).issubset(set(destinations))
    assert "حداکثر 3 گروه" in result["warning_fa"]
    with app.db.session() as session:
        saved = (
            session.query(Destination)
            .filter(Destination.customer_id == customer_id)
            .all()
        )
    assert {int(destination.id) for destination in saved} == set(result["selected"])


def test_selection_under_the_limit_is_kept_and_replaces_the_previous_set(app):
    app.plans.save("small", name="کوچک", group_limit=3)
    customer_id = _customer(app, "reselect", plan_code="small")
    destinations = _destinations(app, 5)

    first = app.customers.select_destinations(customer_id, destinations[:3])
    assert first["selected_count"] == 3
    assert first["warning_fa"] == ""

    second = app.customers.select_destinations(customer_id, destinations[3:])
    assert second["selected_count"] == 2
    assert sorted(second["removed"]) == sorted(first["selected"])
    with app.db.session() as session:
        owned = [
            int(destination.id)
            for destination in session.query(Destination)
            .filter(Destination.customer_id == customer_id)
            .all()
        ]
    assert sorted(owned) == sorted(second["selected"])


def test_groups_of_another_customer_are_never_stolen(app):
    customer_a = _customer(app, "owner-a", plan_code="basic")
    customer_b = _customer(app, "owner-b", plan_code="basic")
    destinations = _destinations(app, 2)
    app.customers.select_destinations(customer_a, destinations)

    result = app.customers.select_destinations(customer_b, destinations)
    assert result["selected_count"] == 0
    assert sorted(result["skipped_foreign"]) == sorted(destinations)
    assert app.customers.get_customer(customer_a)["groups_selected"] == 2


def test_linking_a_group_above_the_plan_limit_is_refused(app):
    app.plans.save("two", name="دو", group_limit=2)
    customer_id = _customer(app, "cap", plan_code="two")
    destinations = _destinations(app, 3)
    for destination_id in destinations[:2]:
        app.customers.link_destination(destination_id, customer_id)
    with pytest.raises(CustomerError):
        app.customers.link_destination(destinations[2], customer_id)


def test_unlimited_plan_has_no_ceiling(app):
    customer_id = _customer(app, "free", plan_code="unlimited")
    assert app.customers.get_customer(customer_id)["group_limit"] == 0
    destinations = _destinations(app, 6)
    result = app.customers.select_destinations(customer_id, destinations)
    assert result["selected_count"] == 6
    assert result["trimmed"] is False


# ----------------------------------------------------------------- daily quota


def test_daily_quota_is_independent_of_the_period_quota(app, source_id):
    customer_id = _customer(
        app, "daily-1", initial_credits=100, quota_limit=100, daily_limit=2
    )
    destinations = _destinations(app, 2)
    app.customers.select_destinations(customer_id, destinations)

    for index, destination_id in enumerate(destinations, start=1):
        delivery_id = _enqueue(app, source_id, destination_id, f"daily-{index}")
        app.customers.charge_delivery(delivery_id, destination_id)

    row = app.customers.get_customer(customer_id)
    assert row["daily_limit"] == 2
    assert row["daily_used"] == 2
    assert row["daily_remaining"] == 0
    assert row["daily_exhausted"] is True
    assert row["quota_used"] == 2  # the period quota is unaffected by the daily one
    assert row["quota_remaining"] == 98
    assert row["blocked_reason"] == "daily"
    assert row["blocked_reason_fa"] == "سهمیهٔ روزانه تمام شده"


def test_daily_quota_stops_the_queue_without_losing_work(app, source_id):
    customer_id = _customer(
        app, "daily-2", initial_credits=100, quota_limit=100, daily_limit=1
    )
    destinations = _destinations(app, 2)
    app.customers.select_destinations(customer_id, destinations)
    account_id = _mock_account_id(app)

    used_id = _enqueue(app, source_id, destinations[0], "used")
    app.customers.charge_delivery(used_id, destinations[0])

    blocked_id = _enqueue(app, source_id, destinations[1], "blocked")
    assert app.queue.claim_next(account_id) is None

    with app.db.session() as session:
        delivery = session.get(Delivery, blocked_id)
        assert delivery.status == "pending"
        assert delivery.attempts == 0


def test_daily_quota_resets_on_the_next_local_day(app, source_id):
    customer_id = _customer(
        app, "daily-3", initial_credits=100, quota_limit=100, daily_limit=1
    )
    destinations = _destinations(app, 2)
    app.customers.select_destinations(customer_id, destinations)
    account_id = _mock_account_id(app)

    used_id = _enqueue(app, source_id, destinations[0], "roll-1")
    app.customers.charge_delivery(used_id, destinations[0])
    # The charged delivery is already published; only the blocked one is queued.
    with app.db.session() as session:
        session.get(Delivery, used_id).status = "published"
        session.commit()
    blocked_id = _enqueue(app, source_id, destinations[1], "roll-2")
    assert app.queue.claim_next(account_id) is None

    # The day lives in the database, so only a new day rolls the counter:
    # restarting the app (or re-selecting groups) cannot reset it.
    yesterday = (datetime.now() - timedelta(days=1)).date().isoformat()
    _set_customer(app, customer_id, daily_reset_on=yesterday)

    report = app.customers.run_period_maintenance()
    assert report["daily_rolled"] >= 1

    row = app.customers.get_customer(customer_id)
    assert row["daily_used"] == 0
    assert row["daily_remaining"] == 1
    assert row["blocked_reason"] == ""

    claimed = app.queue.claim_next(account_id)
    assert claimed is not None
    assert claimed.delivery_id == blocked_id


def test_daily_quota_blocks_the_gate_with_its_own_error_code(app):
    customer_id = _customer(
        app, "daily-4", initial_credits=10, quota_limit=100, daily_limit=1
    )
    _set_customer(app, customer_id, daily_used=1, daily_reset_on=daily_key())
    with app.db.session() as session:
        customer = session.get(Customer, customer_id)
        assert blocked_reason(customer) == "daily"
    assert customer_error_code("daily") == "CUSTOMER_DAILY_QUOTA_EXHAUSTED"


def test_new_day_starts_the_counter_at_zero(app):
    customer_id = _customer(app, "daily-5", initial_credits=10, daily_limit=3)
    with app.db.session() as session:
        customer = session.get(Customer, customer_id)
        customer.daily_used = 3
        customer.daily_reset_on = daily_key()
        assert blocked_reason(customer) == "daily"

        customer.daily_reset_on = "2000-01-01"
        assert ensure_daily(customer) is True
        assert customer.daily_used == 0
        assert blocked_reason(customer) is None


def test_owner_can_change_or_lift_the_daily_quota(app):
    customer_id = _customer(app, "daily-6", initial_credits=50, daily_limit=1)
    _set_customer(app, customer_id, daily_used=1, daily_reset_on=daily_key())

    result = app.customers.set_daily_quota(customer_id, 5)
    assert result["daily_limit"] == 5
    assert app.customers.get_customer(customer_id)["blocked_reason"] == ""

    app.customers.set_daily_quota(customer_id, 0)
    row = app.customers.get_customer(customer_id)
    assert row["daily_limit"] == 0
    assert row["daily_remaining"] is None
    assert row["daily_exhausted"] is False


def test_overview_returns_persian_plan_name_and_status(app):
    """Panels show the plan's owner-facing Persian name, never the raw code."""
    app.customers.create_customer("fa-plan", display_name="علی", plan_code="unlimited")
    row = next(r for r in app.customers.list_overview() if r["code"] == "fa-plan")
    assert row["plan_name"] == "نامحدود"
    assert row["subscription_status_fa"] == "فعال"
    assert "plan_name_fa" not in row
    for item in app.customers.list_customers() + [app.customers.get_customer(row["customer_id"])]:
        assert item["plan_name"] == "نامحدود"


def test_the_catalog_has_one_three_six_and_twelve_month_tiers(app):
    plans = {plan["code"]: plan for plan in app.plans.list_plans()}
    for code in ("basic-12m", "plus-12m", "pro-12m", "unlimited-12m"):
        assert code in plans, code
        assert plans[code]["duration_days"] == 365
        assert plans[code]["active"] is True
    assert plans["basic-12m"]["group_limit"] == 30
    assert plans["unlimited-12m"]["group_limit"] == 0
    assert plans["basic-12m"]["price_toman"] == 36_000_000
    # The older durations stay untouched.
    assert plans["basic"]["duration_days"] == 30
    assert plans["basic-3m"]["duration_days"] == 90
    assert plans["basic-6m"]["duration_days"] == 180


def test_migration_adds_missing_twelve_month_tiers_without_touching_others(tmp_path):
    from sqlalchemy import text

    from mpp.database import Database
    from mpp.database.migrations import _twelve_month_plans, initialize

    database = Database(f"sqlite:///{(tmp_path / 'plans.db').as_posix()}")
    initialize(database.engine)
    with database.engine.begin() as conn:
        conn.execute(text("DELETE FROM subscription_plans WHERE code LIKE '%-12m'"))
        conn.execute(
            text("UPDATE subscription_plans SET price_toman = 12345 WHERE code = 'basic'")
        )
        _twelve_month_plans(conn)
        _twelve_month_plans(conn)  # idempotent
        codes = {
            row[0]
            for row in conn.execute(text("SELECT code FROM subscription_plans"))
        }
        price = conn.execute(
            text("SELECT price_toman FROM subscription_plans WHERE code = 'basic'")
        ).scalar()
    assert {"basic-12m", "plus-12m", "pro-12m", "unlimited-12m"} <= codes
    assert price == 12345
