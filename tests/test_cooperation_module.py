"""The cooperation module: one link, two bots, real verification, no overlap."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from mpp.cooperation import texts as coop_texts


class FakeVerifier:
    """Bot API stand-in: presence is decided by the test, no network."""

    def __init__(self, present: set[int] | None = None) -> None:
        self.present = set(present or [])
        self.calls = 0

    def verify_group(self, external_id, bots):
        self.calls += 1
        return {
            int(bot["id"]): {
                "status": "verified" if int(bot["id"]) in self.present else "missing",
                "error": "" if int(bot["id"]) in self.present else "ربات در گروه نیست",
            }
            for bot in bots
        }


class BrokenVerifier:
    def verify_group(self, external_id, bots):
        raise RuntimeError("network down")


def _bot(app, name: str, user_id: str) -> int:
    app.bots.add(
        name, f"12345:AA{name}bbCCddEEffGG",
        actor="test",
        verification={"ok": True, "username": name, "id": user_id},
    )
    app.cooperation.sync_bots()
    return _coop_bot_id(app, name)


def _add_group(app, link: str) -> None:
    result = app.import_cooperation_groups(link)
    assert result["imported"], result


def _group_id(app, external_id: str) -> int:
    rows = [
        row for row in app.cooperation.list_groups()
        if row["external_id"] == external_id
    ]
    assert rows
    return int(rows[0]["id"])


@pytest.fixture
def no_cooldown(app):
    app.cooperation.set_setting("request_cooldown_seconds", 0, actor="test")
    app.cooperation.set_setting("bots_per_task", 2, actor="test")
    app.cooperation.set_setting("task_timeout_minutes", 60, actor="test")
    return app


# ------------------------------------------------------------------ import/dedupe

def test_links_are_added_once_and_duplicates_are_refused(app):
    result = app.import_cooperation_groups(
        "https://t.me/coop_alpha\nhttps://t.me/coop_alpha\n@coop_beta\n"
    )
    assert [row["external_id"] for row in result["imported"]] == [
        "@coop_alpha", "@coop_beta",
    ]
    assert result["duplicates"] == ["@coop_alpha"]

    again = app.import_cooperation_groups("https://t.me/coop_alpha")
    assert again["imported"] == []
    assert again["duplicates"] == ["@coop_alpha"]


def test_numbers_show_real_counts_and_reports(app):
    _bot(app, "mainbot", "900001")
    _add_group(app, "https://t.me/coop_one")
    _add_group(app, "https://t.me/coop_two")
    stats = app.cooperation.stats()
    assert stats["total_groups"] == 2
    assert stats["waiting"] == 2
    assert stats["completed"] == 0
    assert stats["remaining"] == 2


# ----------------------------------------------------------------- assignment

def test_one_request_returns_one_link_and_the_two_missing_bots(no_cooldown):
    app = no_cooldown
    _bot(app, "firstbot", "900011")
    _bot(app, "secondbot", "900012")
    _add_group(app, "https://t.me/coop_target")

    outcome = app.cooperation.request_task("7001", full_name="داوطلب")
    assert outcome["state"] == "task"
    task = outcome["task"]
    assert task["external_id"] == "@coop_target"
    assert len(task["bots"]) == 2
    assert {bot["username"] for bot in task["bots"]} == {"firstbot", "secondbot"}

    # Asking again without finishing never creates a second group.
    again = app.cooperation.request_task("7001")
    assert again["state"] == "open"
    assert again["task"]["id"] == task["id"]
    assert len(app.cooperation.task_rows()) == 1


def test_two_helpers_never_receive_the_same_group(no_cooldown):
    app = no_cooldown
    _bot(app, "bot_a", "900021")
    _add_group(app, "https://t.me/coop_g1")
    _add_group(app, "https://t.me/coop_g2")

    first = app.cooperation.request_task("7101")
    second = app.cooperation.request_task("7102")
    assert first["state"] == second["state"] == "task"
    assert first["task"]["group_id"] != second["task"]["group_id"]


def test_concurrent_requests_never_share_a_group(no_cooldown):
    app = no_cooldown
    _bot(app, "bot_c", "900031")
    for index in range(3):
        _add_group(app, f"https://t.me/coop_race_{index}")

    def ask(user: str):
        return app.cooperation.request_task(user)

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(ask, [f"72{index:02d}" for index in range(6)]))

    tasks = [outcome["task"] for outcome in outcomes if outcome.get("state") == "task"]
    group_ids = [task["group_id"] for task in tasks]
    assert len(group_ids) == 3, outcomes
    assert len(set(group_ids)) == 3, group_ids
    assert len(app.cooperation.task_rows(status="assigned")) == 3


# --------------------------------------------------------------- verification

def test_verified_done_completes_the_group_and_hands_out_the_next(no_cooldown):
    app = no_cooldown
    first_bot = _bot(app, "bot_d", "900041")
    second_bot = _bot(app, "bot_e", "900042")
    _add_group(app, "https://t.me/coop_done_1")
    _add_group(app, "https://t.me/coop_done_2")

    outcome = app.cooperation.request_task("7301")
    task_id = outcome["task"]["id"]
    verifier = FakeVerifier({first_bot, second_bot})
    result = app.cooperation.submit_done("7301", task_id, verifier=verifier)

    assert result["state"] == "verified"
    assert result["group_completed"] is True
    assert verifier.calls == 1
    assert result["next_task"] is not None
    assert result["next_task"]["group_id"] != outcome["task"]["group_id"]

    completed = app.cooperation.task_rows(status="completed")
    assert [row["id"] for row in completed] == [task_id]
    stats = app.cooperation.stats()
    assert stats["completed"] == 1
    assert stats["assigned"] == 1


def test_a_missing_bot_keeps_the_task_open(no_cooldown):
    app = no_cooldown
    first_bot = _bot(app, "bot_f", "900051")
    _bot(app, "bot_g", "900052")
    _add_group(app, "https://t.me/coop_pending")

    outcome = app.cooperation.request_task("7401")
    result = app.cooperation.submit_done(
        "7401", outcome["task"]["id"], verifier=FakeVerifier({first_bot})
    )
    assert result["state"] == "pending"
    assert result["checked"] is True
    assert {item["username"] for item in result["pending"]} == {"bot_g"}
    assert app.cooperation.task(result["task"]["id"])["status"] == "assigned"
    assert app.cooperation.stats()["completed"] == 0

    # Both bots present now: the same task closes and the group completes.
    result = app.cooperation.submit_done(
        "7401", outcome["task"]["id"],
        verifier=FakeVerifier({first_bot, _coop_bot_id(app, "bot_g")}),
    )
    assert result["state"] == "verified"
    assert result["group_completed"] is True


def _coop_bot_id(app, username: str) -> int:
    return next(
        row["id"] for row in app.cooperation.list_bots() if row["username"] == username
    )


def test_an_unreadable_check_waits_for_the_owner(no_cooldown):
    app = no_cooldown
    _bot(app, "bot_h", "900061")
    _add_group(app, "https://t.me/coop_review")

    outcome = app.cooperation.request_task("7501")
    result = app.cooperation.submit_done(
        "7501", outcome["task"]["id"], verifier=BrokenVerifier()
    )
    assert result["state"] == "pending"
    assert result["checked"] is False
    assert app.cooperation.task(outcome["task"]["id"])["status"] == "needs_review"

    approved = app.cooperation.owner_approve(outcome["task"]["id"], actor="test")
    assert approved["state"] == "verified"
    assert app.cooperation.stats()["completed"] == 1


def test_only_the_assigned_helper_can_finish_a_task(no_cooldown):
    app = no_cooldown
    bot_id = _bot(app, "bot_i", "900071")
    _add_group(app, "https://t.me/coop_owner")
    outcome = app.cooperation.request_task("7601")

    with pytest.raises(ValueError):
        app.cooperation.submit_done(
            "7602", outcome["task"]["id"], verifier=FakeVerifier({bot_id})
        )


# ------------------------------------------------------- release / next task

def test_next_task_releases_the_group_for_someone_else(no_cooldown):
    app = no_cooldown
    _bot(app, "bot_j", "900081")
    _add_group(app, "https://t.me/coop_skip_1")
    _add_group(app, "https://t.me/coop_skip_2")

    first = app.cooperation.request_task("7701")
    skipped = app.cooperation.request_task("7701", next_task=True)
    assert skipped["state"] == "task"
    assert skipped["task"]["group_id"] != first["task"]["group_id"]

    released = next(
        row for row in app.cooperation.list_groups()
        if row["id"] == first["task"]["group_id"]
    )
    assert released["status"] == "waiting"
    assert released["assigned_helper"] == ""

    other = app.cooperation.request_task("7702")
    assert other["task"]["group_id"] == first["task"]["group_id"]


def test_expired_tasks_go_back_to_the_queue(no_cooldown):
    app = no_cooldown
    _bot(app, "bot_k", "900091")
    _add_group(app, "https://t.me/coop_expire")
    outcome = app.cooperation.request_task("7801")

    from mpp.cooperation.models import CooperationTask
    from mpp.database.clock import utcnow

    with app.db.session() as session:
        task = session.get(CooperationTask, outcome["task"]["id"])
        task.deadline_at = utcnow().replace(year=2000)
        session.commit()

    assert app.cooperation.release_expired() == 1
    assert app.cooperation.task(outcome["task"]["id"])["status"] == "expired"
    again = app.cooperation.request_task("7802")
    assert again["task"]["group_id"] == outcome["task"]["group_id"]


# ------------------------------------------------------------ dynamic bots

def test_a_bot_added_later_becomes_required_everywhere(no_cooldown):
    app = no_cooldown
    first = _bot(app, "bot_l", "900101")
    _add_group(app, "https://t.me/coop_dynamic")
    outcome = app.cooperation.request_task("7901")
    app.cooperation.submit_done(
        "7901", outcome["task"]["id"], verifier=FakeVerifier({first})
    )
    assert app.cooperation.stats()["completed"] == 1

    second = _bot(app, "bot_m", "900102")
    groups = app.cooperation.list_groups()
    assert groups[0]["status"] == "waiting"
    assert [bot["username"] for bot in groups[0]["missing_bots"]] == ["bot_m"]

    outcome = app.cooperation.request_task("7902")
    assert [bot["username"] for bot in outcome["task"]["bots"]] == ["bot_m"]
    result = app.cooperation.submit_done(
        "7902", outcome["task"]["id"], verifier=FakeVerifier({second})
    )
    assert result["group_completed"] is True


def test_disabled_group_is_not_handed_out(no_cooldown):
    app = no_cooldown
    _bot(app, "bot_n", "900111")
    _add_group(app, "https://t.me/coop_disabled")
    group_id = _group_id(app, "@coop_disabled")
    app.cooperation.set_group_enabled(group_id, False, actor="test")

    assert app.cooperation.request_task("8001")["state"] == "empty"
    app.cooperation.set_group_enabled(group_id, True, actor="test")
    assert app.cooperation.request_task("8001")["state"] == "task"


def test_owner_can_recycle_a_completed_group(no_cooldown):
    app = no_cooldown
    bot_id = _bot(app, "bot_o", "900121")
    _add_group(app, "https://t.me/coop_recycle")
    outcome = app.cooperation.request_task("8101")
    app.cooperation.submit_done(
        "8101", outcome["task"]["id"], verifier=FakeVerifier({bot_id})
    )
    group_id = outcome["task"]["group_id"]
    assert app.cooperation.stats()["completed"] == 1

    app.cooperation.recycle_group(group_id, reset_presence=True, actor="test")
    group = next(row for row in app.cooperation.list_groups() if row["id"] == group_id)
    assert group["status"] == "waiting"
    assert group["bots_done"] == 0
    assert app.cooperation.request_task("8102")["state"] == "task"


# ------------------------------------------------------------------ reports

def test_completed_group_keeps_the_volunteer_who_finished_it(no_cooldown):
    app = no_cooldown
    bot_id = _bot(app, "bot_u", "900171")
    _add_group(app, "https://t.me/coop_who")
    outcome = app.cooperation.request_task("8501", full_name="همکار نام‌دار")
    app.cooperation.submit_done(
        "8501", outcome["task"]["id"], verifier=FakeVerifier({bot_id})
    )
    group = next(
        row for row in app.cooperation.list_groups()
        if row["id"] == outcome["task"]["group_id"]
    )
    assert group["status"] == "completed"
    assert group["assigned_helper"] == "همکار نام‌دار"
    assert group["assigned_at"] and group["completed_at"]


def test_the_same_task_cannot_be_completed_twice(no_cooldown):
    app = no_cooldown
    bot_id = _bot(app, "bot_v", "900181")
    _add_group(app, "https://t.me/coop_double")
    outcome = app.cooperation.request_task("8601")
    verifier = FakeVerifier({bot_id})
    first = app.cooperation.submit_done("8601", outcome["task"]["id"], verifier=verifier)
    assert first["state"] == "verified"
    again = app.cooperation.submit_done(
        "8601", outcome["task"]["id"], verifier=verifier
    )
    assert again["state"] == "closed"
    helper = app.cooperation.helper_rows()[0]
    assert helper["completed_tasks"] == 1


def test_helpers_and_events_are_recorded(no_cooldown):
    app = no_cooldown
    bot_id = _bot(app, "bot_p", "900131")
    _add_group(app, "https://t.me/coop_report")
    outcome = app.cooperation.request_task("8201", full_name="همکار تست")
    app.cooperation.submit_done(
        "8201", outcome["task"]["id"], verifier=FakeVerifier({bot_id})
    )

    helpers = app.cooperation.helper_rows()
    assert helpers[0]["telegram_user_id"] == "8201"
    assert helpers[0]["completed_tasks"] == 1
    actions = {event["action"] for event in app.cooperation.events(50)}
    assert {"coop_task_assigned", "coop_task_submitted", "coop_group_completed"} <= actions

    history = app.cooperation.helper_history("8201")
    assert [row["id"] for row in history] == [outcome["task"]["id"]]


def test_rate_limit_stops_repeated_requests(app):
    app.cooperation.set_setting("request_cooldown_seconds", 600, actor="test")
    _bot(app, "bot_q", "900141")
    _add_group(app, "https://t.me/coop_rate")
    app.cooperation.request_task("8301")
    app.cooperation.task_rows(status="assigned")
    # A second different helper is fine; only the same user is throttled.
    app.cooperation.request_task("8302")
    # And the same user who already owns an open task gets it back, not a new one.
    assert app.cooperation.request_task("8301")["state"] == "open"


# -------------------------------------------------------------------- views

def test_rejecting_a_group_drops_it_for_everyone_and_hands_the_next(no_cooldown):
    app = no_cooldown
    _bot(app, "rej_bot", "900031")
    _add_group(app, "https://t.me/coop_refused")
    _add_group(app, "https://t.me/coop_next")

    outcome = app.cooperation.request_task("7301")
    assert outcome["state"] == "task"
    refused = int(outcome["task"]["group_id"])
    rejected = app.cooperation.reject_group("7301", int(outcome["task"]["id"]))

    # The same volunteer gets another group right away.
    assert rejected["state"] == "task"
    assert int(rejected["task"]["group_id"]) != refused
    texts, markup = coop_texts.rejected_view(rejected)
    assert "از فهرست خارج شد" in texts
    assert "co:reject:" in json.dumps(markup, ensure_ascii=False)

    # The refused group is gone for everyone, not only for that volunteer.
    row = next(
        row for row in app.cooperation.list_groups() if int(row["id"]) == refused
    )
    assert row["status"] == "disabled"
    app.cooperation.finish_flow("7302")
    other = app.cooperation.request_task("7302")
    assert other.get("state") == "empty" or int(other["task"]["group_id"]) != refused


def test_task_view_contains_the_link_and_every_bot(no_cooldown):
    app = no_cooldown
    _bot(app, "bot_r", "900151")
    _bot(app, "bot_s", "900152")
    # Phase 2: a group needs a checkable identifier to become a mission. A
    # public @name plus an invite link is the real shape of the owner's data, so
    # the task still carries a link while the bots stay verifiable.
    _add_group(app, "https://t.me/coop_invite_view")
    group_id = _group_id(app, "@coop_invite_view")
    app.cooperation.update_group(
        group_id, invite_link="https://t.me/+InviteCoop", actor="test"
    )
    outcome = app.cooperation.request_task("8401")

    text, markup = coop_texts.task_view(outcome["task"])
    assert "https://t.me/+InviteCoop" in text
    assert "@bot_r" in text and "@bot_s" in text
    buttons = json.dumps(markup, ensure_ascii=False)
    # Phase 3 replaced «وظیفهٔ بعدی» with the explicit «رد کردن مأموریت»
    # (co:skip:<id>), which does the same release with the task id named.
    assert "co:ok:" in buttons and "co:skip:" in buttons


def test_sub_bot_cooperation_button_starts_the_module(app):
    from mpp.sub_bots import default_config, handle_update

    _bot(app, "bot_t", "900161")
    _add_group(app, "https://t.me/coop_subbot")
    app.cooperation.set_setting("request_cooldown_seconds", 0, actor="test")
    sent: list[dict] = []

    def call(method, fields):
        if method == "sendMessage":
            sent.append(fields)
        return {"ok": True, "result": {}}

    def callback(user_id: int, data: str) -> dict:
        return {
            "callback_query": {
                "id": "cb",
                "from": {"id": user_id, "first_name": "داوطلب"},
                "message": {"chat": {"id": user_id}},
                "data": data,
            }
        }

    config = default_config()
    handle_update(config, callback(910, "sb:help-us"), call, app=app)
    assert "همکاری" in sent[-1]["text"]
    assert "co:start" in json.dumps(sent[-1]["reply_markup"], ensure_ascii=False)

    sent.clear()
    handle_update(config, callback(910, "co:start"), call, app=app)
    body = sent[-1]["text"]
    assert "coop_subbot" in body
    assert "@bot_t" in body
    assert "co:skip:" in json.dumps(sent[-1]["reply_markup"], ensure_ascii=False)
