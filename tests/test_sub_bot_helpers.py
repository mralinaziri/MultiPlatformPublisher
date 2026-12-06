"""The owner's HELP-2026 volunteer flow also runs inside customer sub-bots."""

from __future__ import annotations

import json

from mpp.database import Destination, HelperTask
from mpp.sub_bots import (
    default_config,
    handle_update,
    validate_config,
    with_helper_button,
)


def _bot_account(app, name: str = "subbot") -> int:
    created = app.bots.add(
        name, "123456:AAbbCCddEEffGG", actor="test",
        verification={"ok": True, "username": name},
    )
    return int(created["id"])


def _recorder() -> tuple[list[dict], object]:
    sent: list[dict] = []

    def call(method: str, fields: dict) -> dict:
        if method == "sendMessage":
            sent.append(fields)
        return {"ok": True, "result": {}}

    return sent, call


def _callback(user_id: int, data: str) -> dict:
    return {
        "callback_query": {
            "id": "cb",
            "from": {"id": user_id, "first_name": "داوطلب"},
            "message": {"chat": {"id": user_id}},
            "data": data,
        }
    }


def test_default_config_carries_a_valid_help_button():
    config = validate_config(default_config())
    button = next(item for item in config["buttons"] if item["action"] == "help")
    assert button["id"] == "help-us"
    assert button["menu"] == "main"
    assert button["label"].startswith("🤝")


def test_old_configs_get_the_help_button_once():
    config = default_config()
    config["buttons"] = [b for b in config["buttons"] if b["action"] != "help"]
    assert with_helper_button(config) is True
    assert with_helper_button(config) is False
    assert sum(1 for b in config["buttons"] if b["action"] == "help") == 1


def test_start_shows_the_help_button_and_the_intro_leads_to_signup(app):
    config = default_config()
    sent, call = _recorder()
    handle_update(
        config,
        {"message": {"chat": {"id": 42}, "from": {"id": 42}, "text": "/start"}},
        call,
    )
    markup = json.dumps(sent[0]["reply_markup"], ensure_ascii=False)
    assert "sb:help-us" in markup

    sent.clear()
    handle_update(config, _callback(42, "sb:help-us"), call)
    # The cooperation module's five actions; no code before the work is done.
    assert "همکاری" in sent[-1]["text"]
    assert "HELP-2026" not in sent[-1]["text"]
    assert "co:start" in json.dumps(sent[-1]["reply_markup"], ensure_ascii=False)


def test_joining_hands_out_that_bot_s_groups_and_done_marks_the_claim(app):
    account_id = _bot_account(app, "subbot")
    other_id = _bot_account(app, "otherbot")
    app.create_destination("@sub_group", account_id, title="گروه زیرمجموعه")
    app.create_destination("@other_group", other_id, title="گروه ربات دیگر")

    config = default_config()
    sent, call = _recorder()
    handle_update(
        config, _callback(900, "h:join"), call,
        app=app, account_id=account_id, bot_username="subbot",
    )
    body = sent[-1]["text"]
    assert "گروه زیرمجموعه" in body
    assert "گروه ربات دیگر" not in body
    assert "@subbot" in body

    with app.db.session() as session:
        task = session.query(HelperTask).one()
        task_id = int(task.id)
        destination_id = int(task.destination_id)
    with app.db.session() as session:
        assert session.get(Destination, destination_id).external_id == "@sub_group"

    sent.clear()
    handle_update(
        config, _callback(900, f"h:done:{task_id}"), call,
        app=app, account_id=account_id, bot_username="subbot",
    )
    assert "ثبت شد" in sent[-1]["text"]
    with app.db.session() as session:
        assert session.get(HelperTask, task_id).status == "bot_add_attempted"


def test_more_waits_while_a_task_is_open_then_assigns_after_verification(app):
    account_id = _bot_account(app, "subbot")
    for order in ("اول", "دوم", "سوم", "چهارم", "پنجم", "ششم"):
        app.create_destination(f"@group_{order}", account_id, title=f"گروه {order}")
    config = default_config()
    sent, call = _recorder()
    handle_update(
        config, _callback(902, "h:join"), call,
        app=app, account_id=account_id, bot_username="subbot",
    )
    with app.db.session() as session:
        open_ids = [int(row.id) for row in session.query(HelperTask).all()]
    assert len(open_ids) == 5

    sent.clear()
    handle_update(
        config, _callback(902, "h:more"), call,
        app=app, account_id=account_id, bot_username="subbot",
    )
    assert "وظیفهٔ باز" in sent[-1]["text"]
    assert "گروه اول" not in sent[-1]["text"]
    with app.db.session() as session:
        assert session.query(HelperTask).count() == 5

    for task_id in open_ids:
        app.helpers.set_task_status(task_id, "verified", actor="test")

    sent.clear()
    handle_update(
        config, _callback(902, "h:more"), call,
        app=app, account_id=account_id, bot_username="subbot",
    )
    assert "گروه ششم" in sent[-1]["text"]
    assert "وظیفهٔ باز" not in sent[-1]["text"]
    with app.db.session() as session:
        assert session.query(HelperTask).count() == 6


def test_a_sub_bot_without_groups_hands_out_the_code(app):
    from mpp.admin.bot import HELP_PROMO_CODE

    account_id = _bot_account(app, "emptybot")
    config = default_config()
    sent, call = _recorder()
    handle_update(
        config, _callback(901, "h:more"), call,
        app=app, account_id=account_id, bot_username="emptybot",
    )
    # No group is left to add: this is exactly when the code is given.
    assert HELP_PROMO_CODE in sent[-1]["text"]
    assert "گروهی برای اضافه‌کردن نمانده" in sent[-1]["text"]
