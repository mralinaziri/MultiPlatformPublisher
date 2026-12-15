"""Phase 3: every cooperation button does one real thing, with a fake Bot API.

No network, no real token, no real database: the ``app`` fixture builds a
temporary SQLite file, and the membership verifier is a scripted stand-in. The
tests drive the same router the manager bot and the sub-bots call, so a passing
test here means the button works in both surfaces.
"""

from __future__ import annotations

import json

import pytest

from mpp.cooperation import router as coop_router
from mpp.cooperation import texts as coop_texts
from mpp.cooperation.models import (
    BotGroupMembership,
    CooperationBot,
    CooperationGroup,
    CooperationNotification,
    CooperationReport,
)
from mpp.cooperation.notify import CooperationNotifier


class FakeVerifier:
    """Bot API stand-in: the test decides which bots are inside."""

    def __init__(self, present: set[str] | None = None, *, broken: bool = False):
        self.present = set(present or [])
        self.broken = broken
        self.calls = 0

    def verify_group(self, external_id, bots):
        self.calls += 1
        if self.broken:
            raise RuntimeError("network down")
        return {
            int(bot["id"]): {
                "status": (
                    "verified" if str(bot["username"]) in self.present else "missing"
                ),
                "error": "" if str(bot["username"]) in self.present else "ربات در گروه نیست",
                "error_code": "",
            }
            for bot in bots
        }


class RecordingSender:
    """The stand-in for the owner bot: records instead of sending."""

    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.sent: list[dict[str, str]] = []

    def __call__(self, text: str, telegram_user_id: str = "") -> bool:
        self.sent.append({"text": text, "to": telegram_user_id})
        return self.ok


def _bot(app, name: str, user_id: str) -> str:
    app.bots.add(
        name, f"12345:AA{name}bbCCddEEffGG",
        actor="test", verification={"ok": True, "username": name, "id": user_id},
    )
    app.cooperation.sync_bots()
    return name


def _group(app, title: str, chat: str, link: str) -> int:
    app.import_cooperation_groups(f"{title} | {chat} | https://t.me/{link}")
    return next(
        row["id"] for row in app.cooperation.list_groups()
        if row["external_id"] == chat
    )


@pytest.fixture
def coop(app):
    app.cooperation.set_setting("request_cooldown_seconds", 0, actor="test")
    app.cooperation.set_setting("bots_per_task", 2, actor="test")
    app.cooperation.set_setting("task_timeout_minutes", 60, actor="test")
    app.cooperation.set_setting("domain_invite_only", False, actor="test")
    app.cooperation.matrix.sleep = lambda _seconds: None
    return app


def _needs_fix_group(app, title: str = "گروه بی‌شناسه", marker: str = "x1") -> int:
    """A real row that no bot can check: no @name, no numeric id."""
    with app.db.session() as session:
        row = CooperationGroup(
            platform="telegram",
            external_id=f"unusable-{marker}",
            title=title,
            invite_link="",
            enabled=True,
            status="needs_review",
            source="panel",
            id_kind="unknown",
        )
        session.add(row)
        session.commit()
        return int(row.id)


def _task(app, *, title="گروه الف", chat="-1005001", link="+coop_a", user="5001"):
    _bot(app, "bot_one", "100001")
    _bot(app, "bot_two", "100002")
    _group(app, title, chat, link)
    outcome = app.cooperation.request_task(user, full_name="داوطلب تست")
    assert outcome["state"] == "task", outcome
    return outcome["task"]


def _call(app, data: str, *, user_id="5001", is_admin=False):
    return coop_router.handle(
        app.cooperation, user={"id": user_id}, data=data, is_admin=is_admin
    )


def _buttons(markup) -> list[dict]:
    return [button for row in (markup or {}).get("inline_keyboard", []) for button in row]


# ------------------------------------------------------------------ menu
def test_menu_has_every_item_and_each_one_opens_a_real_screen(coop):
    app = coop
    task = _task(app)
    menu = _call(app, "co:menu")
    callbacks = {button.get("callback_data") for button in _buttons(menu["markup"])}
    assert {
        "co:start", "co:status", "co:rank", "co:history", "co:guide",
        "co:contact", "co:back",
    } <= callbacks

    for data in ("co:guide", "co:contact"):
        outcome = _call(app, data)
        assert outcome["kind"] == "text" and outcome["markup"]

    status = _call(app, "co:status")
    assert "وضعیت همکاری من" in status["text"]
    assert "امتیاز" in status["text"]

    rank = _call(app, "co:rank")
    assert "رتبه‌بندی همکاران" in rank["text"]

    history = _call(app, "co:history")
    assert "تاریخچه" in history["text"]

    back = _call(app, "co:back")
    assert back["kind"] == "back"
    assert task["id"]  # the task stays open, the menu never consumes it


# --------------------------------------------------------------- mission view
def test_mission_shows_link_bots_progress_and_every_button(coop):
    app = coop
    task = _task(app)
    view = _call(app, "co:start")  # the open mission comes back, not a second group
    assert "گروه الف" in view["text"]
    assert "https://t.me/+coop_a" in view["text"]
    assert "@bot_one" in view["text"] and "@bot_two" in view["text"]
    assert "پیشرفت: 0 از 2" in view["text"]

    buttons = _buttons(view["markup"])
    callbacks = {button.get("callback_data") for button in buttons if button.get("callback_data")}
    assert {
        f"co:ok:{task['id']}",
        f"co:reject:{task['id']}",
        f"co:badlink:{task['id']}",
        f"co:denied:{task['id']}",
        f"co:skip:{task['id']}",
        "co:back",
    } <= callbacks
    urls = [button.get("url") for button in buttons if button.get("url")]
    assert "https://t.me/+coop_a" in urls
    assert "https://t.me/bot_one" in urls and "https://t.me/bot_two" in urls


# ------------------------------------------------------- «انجام شد، بررسی کن»
def test_check_reports_a_real_verified_answer_and_moves_on(coop):
    app = coop
    task = _task(app)
    _group(app, "گروه دوم", "-1005002", "+coop_b")
    app.cooperation.verifier = FakeVerifier({"bot_one", "bot_two"})

    outcome = _call(app, f"co:ok:{task['id']}")

    assert "تأیید شد" in outcome["text"]
    assert "وظیفهٔ بعدی" in outcome["text"]
    assert app.cooperation.task(task["id"])["status"] == "completed"
    assert app.cooperation.stats()["completed"] == 1
    assert app.cooperation.verifier.calls == 1


def test_check_names_the_bot_that_is_still_missing(coop):
    app = coop
    task = _task(app)
    app.cooperation.verifier = FakeVerifier({"bot_one"})

    outcome = _call(app, f"co:ok:{task['id']}")

    assert "هنوز تأیید نشد" in outcome["text"]
    assert "@bot_two" in outcome["text"]
    assert app.cooperation.task(task["id"])["status"] == "assigned"


def test_api_error_is_unknown_and_never_a_fake_approval(coop):
    app = coop
    task = _task(app)
    app.cooperation.verifier = FakeVerifier(broken=True)

    outcome = _call(app, f"co:ok:{task['id']}")

    assert "بررسی خودکار الان ممکن نشد" in outcome["text"]
    assert app.cooperation.task(task["id"])["status"] == "needs_review"
    assert app.cooperation.stats()["completed"] == 0


# ------------------------------------------------------------ report buttons
def test_each_report_button_stores_its_own_reason_and_frees_the_volunteer(coop):
    app = coop
    for index, (data, reason) in enumerate(
        (
            ("co:reject", "refuses_bots"),
            ("co:badlink", "bad_link"),
            ("co:denied", "admin_denied"),
        )
    ):
        task = _task(
            app, title=f"گروه {index}", chat=f"-10060{index}", link=f"+coop_r{index}",
            user=f"51{index}",
        )
        outcome = _call(app, f"{data}:{task['id']}", user_id=f"51{index}")

        assert "گزارش ثبت شد" in outcome["text"], outcome
        rows = app.cooperation.report_rows()
        assert rows[0]["reason"] == reason  # newest first, one claim per button
        assert app.cooperation.task(task["id"])["status"] == "cancelled"

        group = next(
            row for row in app.cooperation.list_groups() if row["id"] == task["group_id"]
        )
        assert group["status"] == "needs_review"
        # A report flags a group; it never disables it for good.
        assert group["enabled"] is True

        # The volunteer is free again: the next mission is handed out at once.
        following = app.cooperation.request_task(f"51{index}")
        assert following["state"] in {"task", "empty"}


def test_the_same_report_twice_is_refused_without_a_second_row(coop):
    app = coop
    task = _task(app)
    _call(app, f"co:reject:{task['id']}")
    again = _call(app, f"co:reject:{task['id']}")
    assert "قبلاً" in again["text"]
    with app.db.session() as session:
        assert session.query(CooperationReport).count() == 1


def test_only_the_assigned_volunteer_may_report(coop):
    app = coop
    task = _task(app, user="5201")
    outcome = _call(app, f"co:reject:{task['id']}", user_id="5202")
    assert outcome["kind"] == "alert"
    assert "مال شما نیست" in outcome["alert"]
    assert app.cooperation.report_rows() == []


# ---------------------------------------------------------------- skip button
def test_skip_returns_the_group_to_another_volunteer(coop):
    app = coop
    task = _task(app, user="5301")
    outcome = _call(app, f"co:skip:{task['id']}", user_id="5301")

    assert "رد شد" in outcome["text"]
    closed = app.cooperation.task(task["id"])
    assert closed["status"] == "cancelled"
    with app.db.session() as session:
        from mpp.cooperation.models import CooperationTask

        assert session.get(CooperationTask, task["id"]).release_reason == "skipped"
    group = next(
        row for row in app.cooperation.list_groups() if row["id"] == task["group_id"]
    )
    assert group["status"] == "waiting"


# --------------------------------------------------------------- owner queue
def test_the_owner_sees_the_report_and_decides_it(coop):
    app = coop
    task = _task(app)
    _call(app, f"co:reject:{task['id']}")
    report_id = app.cooperation.report_rows()[0]["id"]

    # A volunteer never reaches the owner screen.
    blocked = _call(app, "co:reports", is_admin=False)
    assert blocked["kind"] == "alert"

    screen = _call(app, "co:reports", is_admin=True)
    assert "گزارش‌های همکاران" in screen["text"]
    assert "این گروه ربات نمی‌پذیرد" in screen["text"]

    decided = _call(app, f"co:accept:{report_id}", is_admin=True)
    assert "ثبت شد" in decided["text"]
    assert app.cooperation.report_rows() == []
    assert app.cooperation.report_rows(status="accepted")[0]["status"] == "accepted"
    # Accepting a report still does not disable the group.
    group = next(
        row for row in app.cooperation.list_groups() if row["id"] == task["group_id"]
    )
    assert group["enabled"] is True


def test_dismissing_a_report_puts_the_group_back_in_the_queue(coop):
    app = coop
    task = _task(app)
    _call(app, f"co:reject:{task['id']}")
    report_id = app.cooperation.report_rows()[0]["id"]

    _call(app, f"co:dismiss:{report_id}", is_admin=True)

    group = next(
        row for row in app.cooperation.list_groups() if row["id"] == task["group_id"]
    )
    assert group["status"] == "waiting"


# --------------------------------------------------------------- notifications
def test_owner_notices_are_queued_from_the_state_and_sent_once(coop):
    app = coop
    task = _task(app)
    _call(app, f"co:reject:{task['id']}")
    sender = RecordingSender()
    notifier = CooperationNotifier(app.cooperation, app.db, sender=sender)

    first = notifier.tick()
    assert first["queued"]["reports"] == 1
    assert first["delivered"]["sent"] >= 1
    assert any("گزارش همکار" in item["text"] for item in sender.sent)
    assert sender.sent[0]["to"] == ""  # empty = every owner id

    # A second tick does not repeat the same notice.
    before = len(sender.sent)
    second = notifier.tick()
    assert second["queued"]["reports"] == 0
    assert len(sender.sent) == before


def test_the_same_dedupe_key_is_never_stored_twice(coop):
    app = coop
    sender = RecordingSender()
    notifier = CooperationNotifier(app.cooperation, app.db, sender=sender)

    assert notifier.queue_admin(kind="x", dedupe_key="k1", text="یک") is True
    assert notifier.queue_admin(kind="x", dedupe_key="k1", text="دو") is False
    assert notifier.pending() == 1


def test_switching_owner_notices_off_marks_them_skipped(coop):
    app = coop
    task = _task(app)
    _call(app, f"co:reject:{task['id']}")

    app.cooperation.set_setting("notify_admin", False, actor="test")
    sender = RecordingSender()
    notifier = CooperationNotifier(app.cooperation, app.db, sender=sender)

    result = notifier.tick()
    assert result["queued"]["reports"] == 0
    with app.db.session() as session:
        rows = session.query(CooperationNotification).all()
    assert rows == [] or all(row.status == "skipped" for row in rows)


def test_expiry_queues_a_notice_for_the_volunteer(coop):
    app = coop
    task = _task(app, user="5401")
    from mpp.cooperation.models import CooperationTask
    from mpp.database.clock import utcnow

    with app.db.session() as session:
        row = session.get(CooperationTask, task["id"])
        row.deadline_at = utcnow().replace(year=2000)
        row.expires_at = utcnow().replace(year=2000)
        session.commit()

    assert app.cooperation.release_expired() == 1
    sender = RecordingSender()
    notifier = CooperationNotifier(app.cooperation, app.db, sender=sender)
    notifier.flush()
    assert any(item["to"] == "5401" for item in sender.sent)
    assert any("تمام شد" in item["text"] for item in sender.sent)


def test_an_owner_approval_tells_the_volunteer_outside_the_chat(coop):
    app = coop
    task = _task(app, user="5501")
    app.cooperation.verifier = FakeVerifier(broken=True)
    _call(app, f"co:ok:{task['id']}", user_id="5501")

    app.cooperation.owner_approve(task["id"], actor="test")
    sender = RecordingSender()
    notifier = CooperationNotifier(app.cooperation, app.db, sender=sender)
    notifier.flush()
    assert any("تأیید شد" in item["text"] and item["to"] == "5501" for item in sender.sent)


# ------------------------------------------------------------------ sub-bot
def test_the_same_buttons_work_inside_a_customer_sub_bot(coop):
    from mpp.sub_bots import default_config, handle_update

    app = coop
    _task(app, user="5601")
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
    handle_update(config, callback(5601, "co:start"), call, app=app)
    assert "گروه الف" in sent[-1]["text"]
    assert "co:ok:" in json.dumps(sent[-1]["reply_markup"], ensure_ascii=False)

    sent.clear()
    handle_update(config, callback(5601, "co:back"), call, app=app)
    assert sent and "reply_markup" in sent[-1]
    assert "co:" not in sent[-1]["text"]


# ------------------------------------------------------- needs-fix repair

def test_the_needs_fix_queue_is_visible_only_to_the_owner(coop):
    app = coop
    group_id = _needs_fix_group(app, title="گروه بی‌لینک")

    denied = _call(app, "co:fix", user_id="5001", is_admin=False)
    assert denied["kind"] == "alert"

    view = _call(app, "co:fix", user_id="1", is_admin=True)
    assert view["kind"] == "text"
    assert "گروه بی‌لینک" in view["text"]
    callbacks = {button.get("callback_data") for button in _buttons(view["markup"])}
    assert f"co:fixone:{group_id}" in callbacks


def test_a_public_name_fixes_the_group_and_requeues_it(coop):
    app = coop
    group_id = _needs_fix_group(app)
    prompt = _call(app, f"co:fixone:{group_id}", user_id="1", is_admin=True)
    assert "شناسهٔ تازهٔ گروه" in prompt["text"]
    assert app.cooperation.pending_fix("1") == group_id

    answer = coop_router.handle_admin_text(app.cooperation, "1", "@real_group")

    assert answer is not None
    assert "قابل بررسی" in answer[0]
    with app.db.session() as session:
        group = session.get(CooperationGroup, group_id)
    assert group.external_id == "@real_group"
    assert group.id_kind == "username"
    assert app.cooperation.pending_fix("1") is None
    fixed_ids = {row["id"] for row in app.cooperation.needs_fix(limit=50)}
    assert group_id not in fixed_ids


def test_an_invite_link_alone_keeps_the_group_out_of_the_queue(coop):
    app = coop
    group_id = _needs_fix_group(app)
    _call(app, f"co:fixone:{group_id}", user_id="1", is_admin=True)

    answer = coop_router.handle_admin_text(
        app.cooperation, "1", "https://t.me/+onlyinvite"
    )

    assert answer is not None
    assert "هنوز" in answer[0]
    with app.db.session() as session:
        group = session.get(CooperationGroup, group_id)
    assert group.id_kind == "invite"
    assert "https://t.me/+onlyinvite" in (group.invite_link or "")
    assert app.cooperation.pending_fix("1") is None


def test_a_bad_identifier_keeps_the_prompt_open(coop):
    app = coop
    group_id = _needs_fix_group(app)
    _call(app, f"co:fixone:{group_id}", user_id="1", is_admin=True)

    answer = coop_router.handle_admin_text(app.cooperation, "1", "سلام")

    assert answer is not None
    assert "⛔" in answer[0]
    assert app.cooperation.pending_fix("1") == group_id
    with app.db.session() as session:
        assert session.get(CooperationGroup, group_id).id_kind == "unknown"


def test_a_private_chat_link_is_refused_with_its_reason(coop):
    app = coop
    group_id = _needs_fix_group(app)
    _call(app, f"co:fixone:{group_id}", user_id="1", is_admin=True)

    answer = coop_router.handle_admin_text(
        app.cooperation, "1", "https://t.me/c/1234567890/5"
    )

    assert answer is not None and "خصوصی" in answer[0]
    assert app.cooperation.pending_fix("1") == group_id


def test_no_pending_fix_leaves_other_owner_messages_alone(coop):
    app = coop
    assert coop_router.handle_admin_text(app.cooperation, "1", "@anything") is None


# ------------------------------------------------------- live membership
def test_the_live_membership_update_reaches_the_matrix(coop):
    from mpp.collectors.telegram_updates import apply_membership_update

    app = coop
    _bot(app, "bot_live", "100009")
    group_id = _group(app, "گروه زنده", "-1005009", "+live")
    with app.db.session() as session:
        bot = session.query(CooperationBot).filter_by(username="bot_live").one()
        bot.bot_user_id = "100009"
        session.commit()
        bot_id = int(bot.id)

    joined = apply_membership_update(
        app,
        {
            "chat": {"id": -1005009, "username": "live_group"},
            "new_chat_member": {"user": {"id": 100009}, "status": "member"},
        },
        source="collector:bot_live",
    )
    assert joined["applied"] is True
    assert joined["group_id"] == group_id
    assert joined["status"] == "verified"

    kicked = apply_membership_update(
        app,
        {
            "chat": {"id": -1005009, "username": "live_group"},
            "new_chat_member": {"user": {"id": 100009}, "status": "kicked"},
        },
        source="collector:bot_live",
    )
    assert kicked["status"] == "bot_removed"
    with app.db.session() as session:
        cell = session.query(BotGroupMembership).one()
    assert int(cell.group_id) == group_id and int(cell.bot_id) == bot_id
    assert cell.status == "bot_removed"


def test_an_unknown_chat_is_ignored_by_the_live_path(coop):
    from mpp.collectors.telegram_updates import apply_membership_update

    app = coop
    _bot(app, "bot_live2", "100010")
    result = apply_membership_update(
        app,
        {
            "chat": {"id": -1009999999},
            "new_chat_member": {"user": {"id": 100010}, "status": "member"},
        },
    )
    assert result["applied"] is False
    with app.db.session() as session:
        assert session.query(BotGroupMembership).all() == []


def test_task_view_is_plain_text_and_never_mentions_a_token(coop):
    app = coop
    task = _task(app)
    text, markup = coop_texts.task_view(task)
    assert "token" not in text.lower() and "12345" not in text
    assert "co:ok:" in json.dumps(markup, ensure_ascii=False)
