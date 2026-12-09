"""The permission guard: a dead group leaves the send cycle, a healthy one does not."""

from __future__ import annotations

from mpp.core.destination_guard import (
    blocked_count,
    retired_destinations,
    unblock_destinations,
)
from mpp.database import AuditLog, Delivery, Destination


def _destination(app) -> int:
    with app.db.session() as session:
        row = session.query(Destination).order_by(Destination.id).first()
        row.enabled = True
        row.blocked_at = None
        row.consecutive_failures = 0
        session.commit()
        return int(row.id)


def _row(app, destination_id: int) -> Destination:
    with app.db.session() as session:
        return session.get(Destination, destination_id)


def _actions(app, action: str) -> int:
    with app.db.session() as session:
        return int(session.query(AuditLog).filter(AuditLog.action == action).count())


def test_four_denials_keep_the_group_but_five_retire_it(app):
    destination_id = _destination(app)
    for _ in range(4):
        app.delivery.note_destination_outcome(
            destination_id, "needs_manager_review", "PERMISSION_DENIED"
        )
    assert _row(app, destination_id).enabled is True
    assert blocked_count(app.db) == 0

    blocked = app.delivery.note_destination_outcome(
        destination_id, "needs_manager_review", "PERMISSION_DENIED", "no rights"
    )

    assert blocked is True
    row = _row(app, destination_id)
    assert row.enabled is False
    assert row.blocked_at is not None
    assert row.consecutive_failures == 5
    assert row.last_error_code == "PERMISSION_DENIED"
    assert blocked_count(app.db) == 1
    assert _actions(app, "destination_blocked") == 1


def test_chat_not_found_counts_too(app):
    destination_id = _destination(app)
    for _ in range(5):
        app.delivery.note_destination_outcome(
            destination_id, "needs_manager_review", "CHAT_NOT_FOUND"
        )
    assert _row(app, destination_id).enabled is False


def test_a_success_clears_the_counter(app):
    destination_id = _destination(app)
    for _ in range(4):
        app.delivery.note_destination_outcome(
            destination_id, "needs_manager_review", "PERMISSION_DENIED"
        )
    app.delivery.note_destination_outcome(destination_id, "published")
    assert _row(app, destination_id).consecutive_failures == 0

    for _ in range(4):
        app.delivery.note_destination_outcome(
            destination_id, "needs_manager_review", "PERMISSION_DENIED"
        )
    assert _row(app, destination_id).enabled is True


def test_temporary_errors_never_retire_a_healthy_group(app):
    destination_id = _destination(app)
    for _ in range(12):
        app.delivery.note_destination_outcome(
            destination_id, "pending", "FLOOD_WAIT"
        )
    row = _row(app, destination_id)
    assert row.enabled is True
    assert row.blocked_at is None
    assert blocked_count(app.db) == 0


def test_retired_groups_are_counted_apart_from_credit_blocks(app):
    destination_id = _destination(app)
    for _ in range(5):
        app.delivery.note_destination_outcome(
            destination_id, "needs_manager_review", "BOT_NOT_MEMBER"
        )

    summary = app.monitoring_summary()
    assert summary["permission_retired_destinations"] == 1
    assert summary["blocked_destinations"] == 0


def test_unblock_is_dry_run_by_default_and_apply_restores_the_group(app):
    destination_id = _destination(app)
    for _ in range(5):
        app.delivery.note_destination_outcome(
            destination_id, "needs_manager_review", "PERMISSION_DENIED"
        )

    assert [item["id"] for item in retired_destinations(app.db)] == [destination_id]
    dry = unblock_destinations(app.db)
    assert dry["candidates"] == 1 and dry["unblocked"] == 0
    assert _row(app, destination_id).enabled is False

    report = unblock_destinations(app.db, dry_run=False)
    assert report["unblocked"] == 1
    row = _row(app, destination_id)
    assert row.enabled is True
    assert row.blocked_at is None
    assert row.consecutive_failures == 0
    assert _actions(app, "destination_unblocked") == 1


def test_pending_rows_of_a_retired_group_are_not_deleted(app, source_id):
    from mpp.core import Route
    from tests.conftest import ingest

    destination_id = _destination(app)
    message_id = ingest(app, source_id, suffix="guard-queue").message_id
    enqueued = app.queue.enqueue(message_id, [Route(destination_id, "channel_post")])
    for _ in range(5):
        app.delivery.note_destination_outcome(
            destination_id, "needs_manager_review", "PERMISSION_DENIED"
        )

    with app.db.session() as session:
        rows = session.query(Delivery).filter(
            Delivery.destination_id == destination_id,
            Delivery.status == "pending",
        ).count()
    # Nothing is deleted: the TTL sweep owns those rows, not the guard.
    assert rows == len(enqueued.delivery_ids)
