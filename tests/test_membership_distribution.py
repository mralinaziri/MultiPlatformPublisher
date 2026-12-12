"""Hand-out rules: priority, one owner per group, fairness, and auto release."""

from __future__ import annotations

from datetime import timedelta

import pytest

from mpp.cooperation import distribution
from mpp.cooperation.models import CooperationGroup, CooperationTask
from mpp.cooperation.health import CooperationHealth
from mpp.database.clock import utcnow


class AllMissing:
    """Every bot is absent: every assignable group stays real work."""

    def verify_bot(self, external_id, bot):
        return {"status": "missing", "error": "not there", "error_code": ""}


def _bot(app, name: str, user_id: str) -> int:
    app.bots.add(
        name, f"12345:AA{name}bbCCddEEffGG",
        actor="test",
        verification={"ok": True, "username": name, "id": user_id},
    )
    app.cooperation.sync_bots()
    return next(
        row["id"] for row in app.cooperation.list_bots() if row["username"] == name
    )


def _group(app, title: str, chat: str, link: str, *, priority: int = 0) -> int:
    app.import_cooperation_groups(f"{title} | {chat} | https://t.me/{link}")
    row = next(
        item for item in app.cooperation.list_groups() if item["external_id"] == chat
    )
    if priority:
        app.cooperation.set_group_priority(row["id"], priority, actor="test")
    return row["id"]


@pytest.fixture
def coop(app):
    app.cooperation.set_setting("request_cooldown_seconds", 0, actor="test")
    app.cooperation.set_setting("scan_budget_per_minute", 6000, actor="test")
    app.cooperation.set_setting("bots_per_task", 1, actor="test")
    app.cooperation.set_setting("max_open_tasks_per_helper", 5, actor="test")
    app.cooperation.set_setting("domain_invite_only", False, actor="test")
    app.cooperation.matrix.sleep = lambda _seconds: None
    app.cooperation.verifier = AllMissing()
    return app


# -------------------------------------------------------------------- scoring

def test_the_score_prefers_more_missing_bots_and_higher_priority():
    low = distribution.Candidate(group_id=1, missing_bots=1, total_bots=2)
    high = distribution.Candidate(group_id=2, missing_bots=2, total_bots=2)
    assert distribution.score(high) > distribution.score(low)

    plain = distribution.Candidate(group_id=1, missing_bots=1, total_bots=1)
    important = distribution.Candidate(
        group_id=2, missing_bots=1, total_bots=1, priority=100
    )
    assert distribution.score(important) > distribution.score(plain)

    reported = distribution.Candidate(
        group_id=1, missing_bots=1, total_bots=1, open_reports=3
    )
    assert distribution.score(reported) < distribution.score(plain)


def test_weights_come_from_settings_so_the_owner_can_tune_them():
    candidate = distribution.Candidate(group_id=1, missing_bots=1, total_bots=2)
    default_score = distribution.score(candidate)
    heavier = distribution.score(candidate, {"w_missing_bots": 100.0})
    assert heavier > default_score


def test_a_higher_priority_group_is_handed_out_first(coop):
    app = coop
    _bot(app, "d1", "920001")
    _group(app, "Low", "-1005000000001", "+l1", priority=0)
    important = _group(app, "High", "-1005000000002", "+h2", priority=100)

    outcome = app.cooperation.request_task("8801")

    assert outcome["state"] == "task"
    assert outcome["task"]["group_id"] == important


def test_completed_groups_are_not_offered_again(coop):
    app = coop
    _bot(app, "d2", "920002")
    group_id = _group(app, "Done", "-1005000000003", "+d3")
    with app.db.session() as session:
        group = session.get(CooperationGroup, group_id)
        group.status = "completed"
        group.completed_at = utcnow()
        session.commit()

    assert app.cooperation.request_task("8802")["state"] == "empty"


# -------------------------------------------------------------------- fairness

def test_an_open_mission_blocks_a_second_one(coop):
    app = coop
    app.cooperation.set_setting("max_open_tasks_per_helper", 1, actor="test")
    _bot(app, "d3", "920003")
    _group(app, "One", "-1005000000004", "+o4")
    _group(app, "Two", "-1005000000005", "+t5")

    first = app.cooperation.request_task("8803")
    assert first["state"] == "task"
    # The same volunteer never receives a second open group.
    assert app.cooperation.request_task("8803")["state"] == "open"
    # Asking for the next one releases the first, so a swap is always possible.
    swapped = app.cooperation.request_task("8803", next_task=True)
    assert swapped["state"] == "task"
    assert swapped["task"]["group_id"] != first["task"]["group_id"]


def test_a_zero_cap_means_no_limit(coop):
    app = coop
    # 0 is the documented "switched off" value, so a normal hand-out still works.
    app.cooperation.set_setting("max_open_tasks_per_helper", 0, actor="test")
    app.cooperation.set_setting("max_daily_tasks", 0, actor="test")
    _bot(app, "d8", "920008")
    _group(app, "Capped", "-1005000000010", "+cap10")

    assert app.cooperation.request_task("8808")["state"] == "task"


def test_daily_limit_is_reported_not_hidden(coop):
    app = coop
    app.cooperation.set_setting("max_daily_tasks", 1, actor="test")
    bot_id = _bot(app, "d4", "920004")
    _group(app, "Limit", "-1005000000006", "+lm6")
    outcome = app.cooperation.request_task("8804")
    app.cooperation.submit_done(
        "8804", outcome["task"]["id"],
        verifier=type("V", (), {"verify_group": lambda self, e, b: {
            int(bot_id): {"status": "verified", "error": ""}
        }})(),
    )

    assert app.cooperation.request_task("8804")["state"] == "daily_limit"


# --------------------------------------------------------------------- release

def test_an_expired_mission_is_released_without_any_volunteer_asking(coop):
    app = coop
    _bot(app, "d5", "920005")
    group_id = _group(app, "Expire", "-1005000000007", "+ex7")
    outcome = app.cooperation.request_task("8805")
    task_id = outcome["task"]["id"]

    with app.db.session() as session:
        task = session.get(CooperationTask, task_id)
        task.expires_at = utcnow() - timedelta(minutes=1)
        task.deadline_at = task.expires_at          # both fields, as an old row
        session.commit()

    health = CooperationHealth(app.cooperation, app.cooperation.matrix)
    result = health.tick(limit=0)

    assert result["released"] == 1
    with app.db.session() as session:
        task = session.get(CooperationTask, task_id)
        group = session.get(CooperationGroup, group_id)
    assert task.status == "expired"
    assert task.release_reason == "expired"
    assert task.released_at is not None
    assert group.status == "waiting"
    # The group is available for the next volunteer.
    assert app.cooperation.request_task("8806")["state"] == "task"


def test_the_earlier_of_the_two_expiry_fields_wins(coop):
    app = coop
    _bot(app, "d6", "920006")
    _group(app, "Older", "-1005000000008", "+old8")
    outcome = app.cooperation.request_task("8807")
    task_id = outcome["task"]["id"]

    with app.db.session() as session:
        task = session.get(CooperationTask, task_id)
        task.deadline_at = utcnow() - timedelta(days=1)   # an old reader's edit
        session.commit()

    assert app.cooperation.release_expired() == 1


def test_health_tick_never_raises_when_the_verifier_is_missing(coop):
    app = coop
    app.cooperation.verifier = None
    _bot(app, "d7", "920007")
    _group(app, "Broken", "-1005000000009", "+br9")

    health = CooperationHealth(app.cooperation, app.cooperation.matrix)
    result = health.tick(limit=5)

    assert result["released"] == 0
    assert result["scanned"] == 0
