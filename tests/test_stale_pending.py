from __future__ import annotations

from datetime import timedelta

from mpp.core import Route
from mpp.core.delivery_manager import validate_transition
from mpp.database import AuditLog, Delivery, Destination, PublicationJob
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
            row = session.get(Delivery, delivery_id)
            row.created_at = utcnow() - timedelta(hours=hours)
        session.commit()


def _statuses(app, delivery_ids) -> dict[int, str]:
    with app.db.session() as session:
        return {
            delivery_id: session.get(Delivery, delivery_id).status
            for delivery_id in delivery_ids
        }


def test_stale_sweep_is_an_allowed_transition():
    assert validate_transition("pending", "stopped")


def test_dry_run_reports_without_touching_rows(app, source_id):
    enqueued = _queue(app, source_id, suffix="stale-dry")
    _age(app, enqueued.delivery_ids, hours=30)

    report = app.queue.stop_stale_pending(utcnow() - timedelta(hours=24))

    assert report["dry_run"] is True
    assert report["jobs"] == 1
    assert report["deliveries"] == 1
    assert _statuses(app, enqueued.delivery_ids) == {
        enqueued.delivery_ids[0]: "pending"
    }
    with app.db.session() as session:
        assert session.query(AuditLog).filter(
            AuditLog.action == "stop_stale_pending"
        ).count() == 0


def test_apply_stops_only_deliveries_older_than_cutoff(app, source_id):
    old = _queue(app, source_id, suffix="stale-old")
    fresh = _queue(app, source_id, suffix="stale-fresh")
    _age(app, old.delivery_ids, hours=30)

    report = app.queue.stop_stale_pending(
        utcnow() - timedelta(hours=24), reason="stale_cleanup_2026-12", dry_run=False
    )

    assert report["deliveries"] == 1
    assert report["jobs"] == 1
    assert _statuses(app, old.delivery_ids)[old.delivery_ids[0]] == "stopped"
    assert _statuses(app, fresh.delivery_ids)[fresh.delivery_ids[0]] == "pending"
    with app.db.session() as session:
        row = session.get(Delivery, old.delivery_ids[0])
        assert row.last_error_code == "STALE_PENDING"
        assert "stale_cleanup_2026-12" in (row.last_error_text or "")
        assert session.get(PublicationJob, old.job_id).status == "stopped"
        assert session.get(PublicationJob, fresh.job_id).status == "queued"
        audits = (
            session.query(AuditLog)
            .filter(AuditLog.action == "stop_stale_pending")
            .all()
        )
        assert [row.target_id for row in audits] == [str(old.job_id)]
        assert '"stale_cleanup_2026-12"' in audits[0].detail_json


def test_sweep_is_idempotent_and_keeps_the_row_count(app, source_id):
    enqueued = _queue(app, source_id, suffix="stale-idem")
    _age(app, enqueued.delivery_ids, hours=30)
    cutoff = utcnow() - timedelta(hours=24)

    first = app.queue.stop_stale_pending(cutoff, reason="stale_cleanup_2026-12", dry_run=False)
    second = app.queue.stop_stale_pending(cutoff, reason="stale_cleanup_2026-12", dry_run=False)

    assert first["deliveries"] == 1
    assert second["deliveries"] == 0
    assert second["jobs"] == 0
    with app.db.session() as session:
        assert session.query(Delivery).filter(
            Delivery.job_id == enqueued.job_id
        ).count() == 1


def test_unknown_result_is_never_touched_by_the_sweep(app, source_id):
    enqueued = _queue(app, source_id, suffix="stale-unknown")
    _age(app, enqueued.delivery_ids, hours=48)
    with app.db.session() as session:
        row = session.get(Delivery, enqueued.delivery_ids[0])
        row.status = "unknown_result"
        session.commit()

    report = app.queue.stop_stale_pending(
        utcnow() - timedelta(hours=24), dry_run=False
    )

    assert report["deliveries"] == 0
    assert _statuses(app, enqueued.delivery_ids) == {
        enqueued.delivery_ids[0]: "unknown_result"
    }
