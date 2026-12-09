"""TTL for pending deliveries: old rows retire, fresh rows stay, stats stay honest."""

from __future__ import annotations

from datetime import timedelta

import pytest

from mpp.core import Route
from mpp.core.delivery_manager import validate_transition
from mpp.core.ttl import delivery_ttl_hours
from mpp.database import Delivery, Destination
from mpp.database.clock import utcnow
from tests.conftest import ingest


def _queue(app, source_id: int, suffix: str):
    with app.db.session() as session:
        destination_id = session.query(Destination).order_by(Destination.id).first().id
    result = ingest(app, source_id, suffix=suffix)
    return app.queue.enqueue(result.message_id, [Route(destination_id, "channel_post")])


def _age(app, delivery_ids, hours: float) -> None:
    with app.db.session() as session:
        for delivery_id in delivery_ids:
            session.get(Delivery, delivery_id).created_at = utcnow() - timedelta(hours=hours)
        session.commit()


def _status(app, delivery_id: int) -> str:
    with app.db.session() as session:
        return session.get(Delivery, delivery_id).status


def test_expired_is_an_allowed_transition_and_terminal():
    assert validate_transition("pending", "expired")
    assert not validate_transition("expired", "pending")


def test_a_delivery_just_under_the_ttl_is_kept(app, source_id):
    enqueued = _queue(app, source_id, suffix="ttl-under")
    _age(app, enqueued.delivery_ids, hours=48 - 0.1)

    result = app.queue.expire_stale_deliveries(48)

    assert result["deliveries"] == 0
    assert _status(app, enqueued.delivery_ids[0]) == "pending"


def test_a_delivery_just_over_the_ttl_becomes_expired(app, source_id):
    enqueued = _queue(app, source_id, suffix="ttl-over")
    _age(app, enqueued.delivery_ids, hours=48 + 0.1)

    result = app.queue.expire_stale_deliveries(48)

    assert result["deliveries"] == 1
    delivery_id = enqueued.delivery_ids[0]
    assert _status(app, delivery_id) == "expired"
    with app.db.session() as session:
        row = session.get(Delivery, delivery_id)
        assert row.last_error_code == "TTL_EXPIRED_DELIVERY"
        assert "never sent" in (row.last_error_text or "")


def test_a_fresh_delivery_is_untouched(app, source_id):
    enqueued = _queue(app, source_id, suffix="ttl-fresh")

    result = app.queue.expire_stale_deliveries(48)

    assert result["deliveries"] == 0
    assert _status(app, enqueued.delivery_ids[0]) == "pending"


def test_ttl_zero_keeps_the_old_behaviour(app, source_id):
    enqueued = _queue(app, source_id, suffix="ttl-off")
    _age(app, enqueued.delivery_ids, hours=500)

    result = app.queue.expire_stale_deliveries(0)

    assert result["deliveries"] == 0
    assert _status(app, enqueued.delivery_ids[0]) == "pending"


def test_expired_is_counted_apart_from_failed(app, source_id):
    old = _queue(app, source_id, suffix="ttl-stat-old")
    _age(app, old.delivery_ids, hours=72)
    app.queue.expire_stale_deliveries(48)

    stats = app.queue.stats()
    assert stats["expired"] == 1
    assert stats["by_status"].get("failed", 0) == 0
    assert stats["pending"] == 0


def test_the_cli_sweep_can_target_expired_without_touching_fresh_rows(app, source_id):
    old = _queue(app, source_id, suffix="ttl-cli-old")
    fresh = _queue(app, source_id, suffix="ttl-cli-fresh")
    _age(app, old.delivery_ids, hours=72)

    dry = app.queue.stop_stale_pending(utcnow() - timedelta(hours=48), target_status="expired")
    assert dry["target_status"] == "expired"
    assert _status(app, old.delivery_ids[0]) == "pending"

    report = app.queue.stop_stale_pending(
        utcnow() - timedelta(hours=48), dry_run=False, target_status="expired"
    )
    assert report["deliveries"] == 1
    assert _status(app, old.delivery_ids[0]) == "expired"
    assert _status(app, fresh.delivery_ids[0]) == "pending"


def test_the_limit_comes_from_config_and_the_environment(monkeypatch):
    class Sched:
        delivery_ttl_hours = 30.0

    class Config:
        scheduler = Sched()

    monkeypatch.delenv("MPP_DELIVERY_TTL_HOURS", raising=False)
    assert delivery_ttl_hours(Config()) == 30.0
    monkeypatch.setenv("MPP_DELIVERY_TTL_HOURS", "12")
    assert delivery_ttl_hours(Config()) == 12.0
    monkeypatch.setenv("MPP_DELIVERY_TTL_HOURS", "-5")
    assert delivery_ttl_hours(Config()) == 0.0
    monkeypatch.setenv("MPP_DELIVERY_TTL_HOURS", "not-a-number")
    assert delivery_ttl_hours(Config()) == 30.0
    assert delivery_ttl_hours(None) == pytest.approx(48.0)


def test_the_job_is_finalized_after_its_last_delivery_expires(app, source_id):
    from mpp.database import PublicationJob

    enqueued = _queue(app, source_id, suffix="ttl-final")
    _age(app, enqueued.delivery_ids, hours=72)
    app.queue.expire_stale_deliveries(48)

    with app.db.session() as session:
        job = session.get(PublicationJob, enqueued.job_id)
        assert job.status == "stopped"
        assert app.queue.stats()["active_jobs"] == 0
