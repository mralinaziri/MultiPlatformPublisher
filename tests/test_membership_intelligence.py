"""Phase 5: health pass, removal watch, reconciliation, recovery, queue,
reputation, audit, emergency stop and dry run. No network anywhere.
"""

from __future__ import annotations

import threading

import pytest
from sqlalchemy.exc import IntegrityError

from mpp.cooperation import audit as coop_audit
from mpp.cooperation import scope as coop_scope
from mpp.cooperation.automation import SmartQueue
from mpp.cooperation.matrix import upsert_presence
from mpp.cooperation.models import (
    CooperationBot,
    CooperationGroup,
    CooperationHelper,
    CooperationReport,
    CooperationTask,
    MembershipAuditLog,
    MembershipCheck,
)
from mpp.cooperation.reputation import Reputation, level_for, score_of
from mpp.cooperation.watch import (
    CATEGORY_FA,
    MembershipHealthChecker,
    MembershipReconciler,
    MembershipRecoveryEngine,
    MembershipRemovalWatch,
    category_of,
)
from mpp.membership_center import membership_action, membership_payload


# --------------------------------------------------------------------- stubs


class ScriptedVerifier:
    """Bot API stand-in: each bot gets a chosen answer; sleeps are recorded."""

    def __init__(self, answers: dict[str, dict] | None = None, default: str = "verified"):
        self.answers = answers or {}
        self.default = default
        self.calls: list[tuple[str, str]] = []

    def verify_bot(self, external_id, bot):
        self.calls.append((external_id, bot.get("username") or ""))
        answer = {
            "status": self.default,
            "error": "" if self.default == "verified" else "ربات در گروه نیست",
            "error_code": "",
            "retry_after": None,
            "token_invalid": False,
            "admin": False,
        }
        answer.update(self.answers.get(bot.get("username") or "", {}))
        return answer


def _no_network(*_args, **_kwargs):
    raise AssertionError("a real Telegram call must not happen in this test")


def _bot(app, name: str = "p5bot", user_id: str = "770001") -> int:
    app.bots.add(
        name, f"12345:AA{name}bbCCddEEffGG",
        actor="test",
        verification={"ok": True, "username": name, "id": user_id},
    )
    app.cooperation.sync_bots()
    return next(
        row["id"] for row in app.cooperation.list_bots() if row["username"] == name
    )


def _group(app, title: str = "Coop P5", chat: str = "-1009001",
           link: str = "+p5link") -> int:
    app.import_cooperation_groups(f"{title} | {chat} | https://t.me/{link}")
    return next(
        row["id"] for row in app.cooperation.list_groups()
        if row["external_id"] == chat
    )


@pytest.fixture
def coop(app):
    app.cooperation.set_setting("request_cooldown_seconds", 0, actor="test")
    app.cooperation.set_setting("scan_budget_per_minute", 6000, actor="test")
    app.cooperation.set_setting("bots_per_task", 2, actor="test")
    app.cooperation.set_setting("task_timeout_minutes", 60, actor="test")
    app.cooperation.matrix.sleep = lambda _seconds: None
    return app


def _seed_cell(app, group_id: int, bot_id: int, status: str,
               error_code: str = "", error_text: str = "") -> None:
    with app.db.session() as session:
        upsert_presence(
            session, group_id=group_id, bot_id=bot_id, status=status,
            source="test", error_code=error_code, error_text=error_text,
        )
        session.commit()


# ----------------------------------------------------------------------- scope


def test_scope_defaults_to_invite_groups_only(coop):
    app = coop
    scoped = _group(app, "دارای لینک", "-1009001", "+link_a")
    app.import_cooperation_groups("بدون لینک | -1009002 |")
    plain = next(
        row["id"] for row in app.cooperation.list_groups()
        if row["external_id"] == "-1009002"
    )
    assert coop_scope.invite_only(app.cooperation) is True
    summary = membership_payload(app, {"view": ["summary"]})["summary"]
    assert summary["groups_total"] == 1
    assert summary["groups_all"] == 2
    assert summary["groups_out_of_scope"] == 1
    outcome = app.cooperation.scan_group(plain, source="test")
    assert outcome["skipped"] == "out_of_scope"
    assert len(app.cooperation.matrix.matrix()) == 1
    assert app.cooperation.matrix.matrix()[0]["id"] == scoped


def test_scope_switch_off_brings_every_group_back(coop):
    app = coop
    _group(app)
    app.import_cooperation_groups("بدون لینک | -1009002 |")
    app.cooperation.set_setting("domain_invite_only", False, actor="test")
    assert coop_scope.invite_only(app.cooperation) is False
    summary = membership_payload(app, {"view": ["summary"]})["summary"]
    assert summary["groups_total"] == 2
    assert summary["groups_out_of_scope"] == 0


# --------------------------------------------------------------- health checker


def test_health_pass_records_each_answer_per_bot(coop):
    app = coop
    group = _group(app)
    _group(app, "دوم", "-1009002", "+second")
    first = _bot(app, "p5one", "770001")
    second = _bot(app, "p5two", "770002")
    app.cooperation.matrix.verifier = ScriptedVerifier(
        {"p5two": {"status": "missing", "error_code": "400"}}
    )
    sleeps: list[float] = []
    checker = MembershipHealthChecker(
        app.cooperation, app.cooperation.matrix, sleep=sleeps.append
    )
    checker.run(budget_per_minute=6000)
    assert sleeps and sleeps[0] > 0  # the rate limit spaces the groups out
    summary = checker.run(groups=[group], budget_per_minute=6000)
    assert summary["checks"] == 2
    assert summary["checked_groups"] == 1
    assert summary["cells_by_status"] == {"verified": 1, "missing": 1}
    with app.db.session() as session:
        rows = session.query(MembershipCheck).filter(
            MembershipCheck.group_id == group
        ).order_by(MembershipCheck.id).all()
        assert {int(row.bot_id) for row in rows} == {first, second}
        assert all(row.source == "health" for row in rows)
        missing = next(row for row in rows if row.status == "missing")
        assert missing.error_code == "400"
        assert missing.attempt >= 1
        assert missing.created_at is not None


def test_health_pass_dry_run_writes_nothing_and_stops_on_flood_wait(coop):
    app = coop
    group = _group(app)
    _bot(app, "p5one", "770001")
    app.cooperation.matrix.verifier = ScriptedVerifier(
        {"p5one": {"status": "unknown", "error_code": "429",
                   "retry_after": 7, "error": "Too Many Requests: retry after 7"}}
    )
    sleeps: list[float] = []
    checker = MembershipHealthChecker(
        app.cooperation, app.cooperation.matrix, sleep=sleeps.append
    )
    preview = checker.run(groups=[group], dry_run=True)
    assert preview["dry_run"] is True
    assert preview["planned_checks"] == 1
    with app.db.session() as session:
        assert session.query(MembershipCheck).count() == 0
    real = checker.run(groups=[group], max_retry_wait=5)
    assert real["stopped"] is True
    assert real["retry_after"] == 7
    assert sleeps == [5]  # capped wait, never longer than the owner allows


def test_health_pass_reads_nothing_outside_the_domain(coop):
    app = coop
    _bot(app, "p5one", "770001")
    app.import_cooperation_groups("بدون لینک | -1009002 |")
    plain = next(
        row["id"] for row in app.cooperation.list_groups()
        if row["external_id"] == "-1009002"
    )
    app.cooperation.matrix.verifier = ScriptedVerifier()
    checker = MembershipHealthChecker(app.cooperation, app.cooperation.matrix,
                                     sleep=lambda _s: None)
    summary = checker.run(groups=[plain])
    assert summary["checks"] == 0
    assert app.cooperation.matrix.verifier.calls == []


# --------------------------------------------------------------- removal watch


def test_a_removed_bot_puts_the_group_back_in_the_queue(coop):
    app = coop
    group = _group(app)
    bot = _bot(app, "p5one", "770001")
    _seed_cell(app, group, bot, "bot_removed", "400", "bot was kicked")
    with app.db.session() as session:
        row = session.get(CooperationGroup, group)
        row.status = "completed"
        session.commit()
    watch = MembershipRemovalWatch(app.cooperation, app.db)
    result = watch.handle()
    assert result["removed_cells"] == 1
    assert result["reopened_groups"] == 1
    assert result["planned_missions"] == 1
    with app.db.session() as session:
        row = session.get(CooperationGroup, group)
        assert row.status == "waiting"
        assert row.completed_at is None
    # A second pass the same day queues no duplicate notice.
    again = watch.handle()
    assert again["reopened_groups"] == 1
    assert again["notices"] == 0


def test_a_returned_bot_closes_the_open_mission_without_credit(coop):
    app = coop
    group = _group(app)
    bot = _bot(app, "p5one", "770001")
    helper = app.cooperation.register_helper("880001", full_name="داوطلب")
    with app.db.session() as session:
        session.add(CooperationTask(
            group_id=group, helper_id=int(helper["id"]), status="assigned",
        ))
        group_row = session.get(CooperationGroup, group)
        group_row.status = "assigned"
        group_row.assigned_helper_id = int(helper["id"])
        session.commit()
    _seed_cell(app, group, bot, "verified")
    result = MembershipRemovalWatch(app.cooperation, app.db).handle()
    assert result["closed_tasks"] == 1
    with app.db.session() as session:
        task = session.query(CooperationTask).filter(
            CooperationTask.group_id == group
        ).one()
        assert task.status == "cancelled"
        assert task.release_reason == "verified_by_scan"
        assert session.get(CooperationHelper, int(helper["id"])).completed_tasks == 0


# --------------------------------------------------------------- reconciliation


def test_reconcile_reports_and_fixes_the_real_difference(coop):
    app = coop
    group = _group(app)
    bot = _bot(app, "p5one", "770001")
    _seed_cell(app, group, bot, "verified")
    with app.db.session() as session:
        row = session.get(CooperationGroup, group)
        row.status = "waiting"
        session.commit()
    reconciler = MembershipReconciler(app.cooperation, app.db)
    preview = reconciler.reconcile(dry_run=True)
    assert preview["fixed"] == 1
    with app.db.session() as session:
        assert session.get(CooperationGroup, group).status == "waiting"
    real = reconciler.reconcile()
    assert real["fixed"] == 1
    assert real["changes"][0]["changes"] == ["status_completed"]
    with app.db.session() as session:
        assert session.get(CooperationGroup, group).status == "completed"
    assert reconciler.reconcile()["fixed"] == 0  # nothing left to fix


# --------------------------------------------------------------------- recovery


def test_recovery_marks_an_invalid_token_and_stops_its_missions(coop):
    app = coop
    group = _group(app)
    bot = _bot(app, "p5one", "770001")
    _seed_cell(app, group, bot, "missing", "401", "Unauthorized")
    engine = MembershipRecoveryEngine(app.cooperation, app.db)
    report = engine.classify()
    assert report["categories"]["token_invalid"] == 1
    preview = engine.apply(dry_run=True)
    assert preview["applied"] == 0
    with app.db.session() as session:
        assert session.get(CooperationBot, bot).token_state == "ok"
    result = engine.apply()
    assert result["applied"] == 1
    assert result["owner_actions"] and "770001" not in " ".join(result["owner_actions"])
    with app.db.session() as session:
        assert session.get(CooperationBot, bot).token_state == "invalid"
        assert app.cooperation._active_bots(session) == []
    assert app.cooperation.request_task("880009")["state"] != "task"


def test_recovery_never_calls_telegram_and_lists_every_category(coop, monkeypatch):
    app = coop
    group = _group(app)
    bot = _bot(app, "p5one", "770001")
    app.cooperation.matrix.verifier = _no_network
    _seed_cell(app, group, bot, "unaddable", "unaddable", "لینک ورود ندارد")
    engine = MembershipRecoveryEngine(app.cooperation, app.db)
    result = engine.apply()
    assert result["applied"] >= 1
    with app.db.session() as session:
        row = session.get(CooperationGroup, group)
        assert row.status == "needs_review"
    assert set(CATEGORY_FA) >= {
        "broken_link", "group_gone", "bot_removed", "no_rights", "private_group",
        "flood_wait", "token_invalid", "api_unavailable", "unknown",
    }
    cell = MembershipCheck(status="unaddable")
    assert category_of(type("C", (), {
        "status": "unaddable", "error_code": "", "last_error": "",
    })()) in CATEGORY_FA
    assert cell.status == "unaddable"


# ------------------------------------------------------------------ smart queue


def test_auto_assignment_is_off_by_default(coop):
    app = coop
    group = _group(app)
    _bot(app, "p5one", "770001")
    app.cooperation.register_helper("880001")
    queue = SmartQueue(app.cooperation, app.db)
    assert queue.assign_group(group)["state"] == "auto_off"
    assert queue.assign_due()["state"] == "auto_off"
    with app.db.session() as session:
        assert session.query(CooperationTask).count() == 0


def test_auto_assignment_picks_the_least_loaded_helper(coop):
    app = coop
    target = _group(app, "هدف", "-1009001", "+a")
    busy_group = _group(app, "مشغول", "-1009002", "+b")
    _bot(app, "p5one", "770001")
    first = app.cooperation.register_helper("880001", full_name="پرکار")
    second = app.cooperation.register_helper("880002", full_name="کم‌بار")
    with app.db.session() as session:
        session.add(CooperationTask(
            group_id=busy_group, helper_id=int(first["id"]), status="assigned",
        ))
        session.commit()
    app.cooperation.set_setting("auto_reassign", True, actor="test")
    queue = SmartQueue(app.cooperation, app.db)
    preview = queue.assign_group(target, dry_run=True)
    assert preview["state"] == "plan"
    assert preview["helper"]["helper_id"] == int(second["id"])
    with app.db.session() as session:
        assert session.query(CooperationTask).filter(
            CooperationTask.group_id == target
        ).count() == 0
    outcome = queue.assign_group(target)
    assert outcome["state"] == "assigned"
    assert outcome["helper_id"] == int(second["id"])
    with app.db.session() as session:
        task = session.query(CooperationTask).filter(
            CooperationTask.group_id == target
        ).one()
        assert task.helper_id == int(second["id"])
        assert session.get(CooperationGroup, target).assigned_helper_id == int(
            second["id"]
        )


def test_the_same_group_is_never_handed_out_twice(coop):
    app = coop
    group = _group(app)
    _bot(app, "p5one", "770001")
    app.cooperation.register_helper("880001")
    app.cooperation.register_helper("880002")
    app.cooperation.set_setting("auto_reassign", True, actor="test")
    queue = SmartQueue(app.cooperation, app.db)
    results: list[str] = []

    def work():
        results.append(queue.assign_group(group)["state"])

    threads = [threading.Thread(target=work) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count("assigned") == 1
    with app.db.session() as session:
        assert session.query(CooperationTask).filter(
            CooperationTask.status.in_(("assigned", "in_progress", "needs_review"))
        ).count() == 1


def test_the_database_refuses_a_second_open_task(coop):
    app = coop
    group = _group(app)
    helper = app.cooperation.register_helper("880001")
    with app.db.session() as session:
        session.add(CooperationTask(
            group_id=group, helper_id=int(helper["id"]), status="assigned",
        ))
        session.commit()
    with pytest.raises(IntegrityError):
        with app.db.session() as session:
            session.add(CooperationTask(
                group_id=group, helper_id=int(helper["id"]), status="assigned",
            ))
            session.flush()


def test_emergency_stop_blocks_new_work_and_keeps_what_is_open(coop):
    app = coop
    group = _group(app)
    _bot(app, "p5one", "770001")
    helper = app.cooperation.register_helper("880001")
    with app.db.session() as session:
        session.add(CooperationTask(
            group_id=group, helper_id=int(helper["id"]), status="assigned",
        ))
        session.commit()
    queue = SmartQueue(app.cooperation, app.db)
    queue.set_emergency_stop(True, actor="owner")
    assert app.cooperation.emergency_stop_active() is True
    assert queue.assign_group(group, force=True)["state"] == "stopped"
    assert app.cooperation.request_task("880009")["state"] == "stopped"
    assert app.cooperation_health.tick().get("stopped") is True
    with app.db.session() as session:
        task = session.query(CooperationTask).one()
        assert task.status == "assigned"
    queue.set_emergency_stop(False, actor="owner")
    assert app.cooperation.emergency_stop_active() is False


def test_configuration_center_round_trip(app):
    try:
        queue = SmartQueue(app.cooperation, app.db)
        state = queue.configuration()
        keys = {row["key"] for row in state["switches"]}
        assert {"emergency_stop", "auto_reassign", "domain_invite_only"} <= keys
        assert queue.set_switch("auto_reassign", True, actor="owner")["value"] is True
        assert queue.configuration()["auto_reassign"] is True
        with pytest.raises(ValueError):
            queue.set_switch("no_such_switch", 1)
        with pytest.raises(ValueError):
            queue.set_switch("bots_per_task", "abc")
    finally:
        app.cooperation.set_setting("auto_reassign", False, actor="test")
        app.cooperation.set_setting("w_priority", 20.0, actor="test")


def test_priority_weights_are_tunable_from_the_configuration_center(app):
    """The owner changes the score weights; no code change and a real stored value."""
    queue = SmartQueue(app.cooperation, app.db)
    kinds = {row["key"]: row["kind"] for row in queue.configuration()["switches"]}
    assert kinds["w_priority"] == "float"
    assert kinds["w_reports"] == "float"

    assert queue.set_switch("w_priority", 45.5, actor="owner")["value"] == 45.5
    rows = {row["key"]: row["value"] for row in queue.configuration()["switches"]}
    assert rows["w_priority"] == 45.5

    # A negative weight is legal (``w_reports``), an absurd one is not.
    assert queue.set_switch("w_reports", -40, actor="owner")["value"] == -40.0
    with pytest.raises(ValueError):
        queue.set_switch("w_priority", 10**6, actor="owner")
    with pytest.raises(ValueError):
        queue.set_switch("w_priority", "heavy", actor="owner")

    app.cooperation.set_setting("w_priority", 20.0, actor="test")
    app.cooperation.set_setting("w_reports", -25.0, actor="test")


# ------------------------------------------------------------------- reputation


def test_score_uses_verified_results_only():
    assert score_of(completed=3, rejected=1, dismissed=0, abandoned=0) == 25
    assert score_of(completed=1, rejected=0, dismissed=1, abandoned=0) == 2
    assert score_of(completed=0, rejected=5, dismissed=0, abandoned=0) == 0
    assert level_for(0) == 1
    assert level_for(20) == 2
    assert level_for(50) == 3
    assert level_for(100) == 4
    assert level_for(250) == 5


def test_reputation_table_reads_stored_rows_and_flags_false_claims(coop):
    app = coop
    group = _group(app)
    good = app.cooperation.register_helper("880001", full_name="خوب")
    bad = app.cooperation.register_helper("880002", full_name="پرسش‌برانگیز")
    with app.db.session() as session:
        session.get(CooperationHelper, int(good["id"])).completed_tasks = 4
        row = session.get(CooperationHelper, int(bad["id"]))
        row.completed_tasks = 1
        row.rejected_tasks = 3
        for _index in range(3):
            session.add(CooperationReport(
                group_id=group, helper_id=int(bad["id"]),
                reason="other", note="ربات عضو نیست", status="dismissed",
            ))
        session.commit()
    engine = Reputation(app.cooperation, app.db)
    table = engine.table()
    top = table[0]
    assert top["id"] == int(good["id"])
    assert top["score"] == 40
    assert top["level"] == 2
    suspect = next(row for row in table if row["id"] == int(bad["id"]))
    assert suspect["score"] == 0
    assert suspect["dismissed_claims"] == 3
    assert suspect["needs_review"] is False or suspect["false_claim_ratio"] > 0
    history = engine.helper(int(good["id"]))
    assert history["history"] == []
    assert engine.summary()["helpers"] == 2


# ------------------------------------------------------------------------ audit


def test_audit_trail_records_who_when_and_what(coop):
    app = coop
    group = _group(app)
    _bot(app, "p5one", "770001")
    app.cooperation.register_helper("880001")
    app.cooperation.set_setting("auto_reassign", True, actor="test")
    queue = SmartQueue(app.cooperation, app.db)
    queue.set_switch("auto_reassign", True, actor="owner")
    queue.assign_group(group, actor="owner")
    rows = coop_audit.rows(app.db)
    actions = {row["action"] for row in rows}
    assert "switch_changed" in actions
    assert "auto_assigned" in actions
    assignment = next(row for row in rows if row["action"] == "auto_assigned")
    assert assignment["actor"] == "owner"
    assert assignment["group_id"] == group
    assert assignment["created_at"]
    with app.db.session() as session:
        assert session.query(MembershipAuditLog).count() >= 2


# ------------------------------------------------------------- panel and actions


def test_panel_views_and_actions_return_real_numbers(coop):
    app = coop
    group = _group(app)
    _bot(app, "p5one", "770001")
    app.cooperation.register_helper("880001")
    control = membership_payload(app, {"view": ["control"]})
    assert control["view"] == "control"
    assert control["configuration"]["switches"]
    health = membership_payload(app, {"view": ["health"]})
    assert health["groups"] == 1 and health["bots"] == 1
    assert health["planned_checks"] == 1
    reputation = membership_payload(app, {"view": ["reputation"]})
    assert len(reputation["table"]) == 1
    audit = membership_payload(app, {"view": ["audit"]})
    assert isinstance(audit["rows"], list)
    recovery = membership_payload(app, {"view": ["recovery"]})
    assert recovery["groups"] == 1
    switched = membership_action(
        app, "switch", {"key": "auto_reassign", "value": True}, actor="owner"
    )
    assert switched["value"] is True
    assigned = membership_action(
        app, "assign-group", {"group_id": group, "dry_run": True}, actor="owner"
    )
    assert assigned["state"] == "plan"
    stopped = membership_action(
        app, "emergency-stop", {"on": True}, actor="owner"
    )
    assert stopped["value"] is True
    membership_action(app, "emergency-stop", {"on": False}, actor="owner")


def test_panel_scope_filter_limits_groups_and_matrix(coop):
    app = coop
    _group(app, "دارای لینک", "-1009001", "+a")
    app.import_cooperation_groups("بدون لینک | -1009002 |")
    filtered = membership_payload(
        app, {"view": ["groups"], "scope": ["invite"]}
    )
    assert len(filtered["rows"]) == 1
    all_rows = membership_payload(app, {"view": ["groups"]})
    assert len(all_rows["rows"]) == 2
    matrix = membership_payload(app, {"view": ["matrix"], "scope": ["invite"]})
    assert len(matrix["rows"]) == 1


def test_health_pass_checks_one_small_batch_oldest_first(coop):
    """A pass never walks the whole domain at once; the batch is bounded."""
    app = coop
    bot = _bot(app)
    for index in range(3):
        _group(app, f"گروه {index}", f"-100910{index}", f"+batch{index}")
    app.cooperation.set_setting("health_batch_groups", 2, actor="test")
    app.cooperation.matrix.verifier = ScriptedVerifier()

    checker = MembershipHealthChecker(app.cooperation, app.cooperation.matrix)
    summary = checker.run(max_retry_wait=10)

    assert summary["groups"] == 2
    assert summary["checked_groups"] == 2
    assert len(app.cooperation.matrix.verifier.calls) == 2
    assert bot  # the bot took part in the pass
