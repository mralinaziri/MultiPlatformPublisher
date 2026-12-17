from __future__ import annotations

import asyncio

from mpp.admin import AdminBot
from mpp.database import Delivery
from tests.conftest import make_delivery


def _fake_gate(bot: AdminBot) -> None:
    """Answer the channel gate without a network call (K-093).

    ``MembershipGate`` asks the Bot API for a non-admin user. A unit test must
    not depend on that: the stand-in answers "member" immediately, so the same
    code path runs with no socket.
    """
    from mpp.membership import MembershipGate

    bot.membership = MembershipGate(  # type: ignore[assignment]
        lambda method, payload: {"ok": True, "result": {"status": "member"}}
    )


def _bot(app) -> tuple[AdminBot, list[str]]:
    bot = AdminBot("token", [1], app)
    sent: list[str] = []

    async def fake_send(chat_id, text, reply_markup=None, parse_mode=None):
        sent.append(text)

    bot.send = fake_send  # type: ignore[method-assign]
    _fake_gate(bot)
    return bot, sent


def test_unauthorized_user_is_rejected(app):
    bot, sent = _bot(app)
    asyncio.run(
        bot.handle_update(
            {"message": {"chat": {"id": 1}, "from": {"id": 2}, "text": "/status"}}
        )
    )
    # Unknown users are self-registered and start at the two-bot step.
    assert "اتصال و مدیریت ۲ ربات" in sent[-1]


def test_status_command(app):
    bot, sent = _bot(app)
    asyncio.run(
        bot.handle_update(
            {"message": {"chat": {"id": 1}, "from": {"id": 1}, "text": "/status"}}
        )
    )
    assert "وضعیت سامانه" in sent[-1]


def test_callback_approves_review(app, source_id):
    claimed = make_delivery(
        app, source_id, destination_external_id="@mock-channel:denied", suffix="bot1"
    )
    asyncio.run(app.delivery.process(claimed))

    bot, _sent = _bot(app)
    answered: list[str] = []

    async def fake_answer(callback_id, text):
        answered.append(text)

    bot._answer = fake_answer  # type: ignore[method-assign]

    asyncio.run(
        bot.handle_update(
            {
                "callback_query": {
                    "id": "cb1",
                    "from": {"id": 1},
                    "message": {"chat": {"id": 1}},
                    "data": f"approve:{claimed.delivery_id}",
                }
            }
        )
    )
    assert any("تأیید" in text for text in answered)
    with app.db.session() as session:
        delivery = session.get(Delivery, claimed.delivery_id)
        assert delivery.status == "pending"


def test_setup_flow_arms_first_real_run(app):
    bot, sent = _bot(app)
    asyncio.run(
        bot.handle_update(
            {"message": {"chat": {"id": 1}, "from": {"id": 1}, "text": "/setup"}}
        )
    )
    assert "آماده‌سازی اولین اجرا" in sent[-1]
    assert app.is_first_run_armed() is False

    answered: list[str] = []

    async def fake_answer(callback_id, text):
        answered.append(text)

    bot._answer = fake_answer  # type: ignore[method-assign]
    asyncio.run(
        bot.handle_update(
            {
                "callback_query": {
                    "id": "cb-arm",
                    "from": {"id": 1},
                    "data": "arm:confirm",
                    "message": {"chat": {"id": 1}},
                }
            }
        )
    )
    assert app.is_first_run_armed() is True
    assert "✅ انجام شده" in sent[-1]


def test_addsource_and_adddest_commands(app):
    bot, sent = _bot(app)
    asyncio.run(
        bot.handle_update(
            {
                "message": {
                    "chat": {"id": 1},
                    "from": {"id": 1},
                    "text": "/addsource @source-ch عنوان",
                }
            }
        )
    )
    assert "منبع ساخته شد" in sent[-1]

    account_id = app.accounts_overview()[0]["id"]
    asyncio.run(
        bot.handle_update(
            {
                "message": {
                    "chat": {"id": 1},
                    "from": {"id": 1},
                    "text": f"/adddest @dest-group {account_id} گروه",
                }
            }
        )
    )
    assert "مقصد ساخته شد" in sent[-1]
    assert any(row["external_id"] == "@dest-group" for row in app.destinations_overview())
    assert any(row["external_id"] == "@source-ch" for row in app.sources_overview())


def test_dryrun_command_previews_pending(app, source_id):
    from mpp.core import Route
    from mpp.database import Destination
    from tests.conftest import ingest

    with app.db.session() as session:
        destination_id = session.query(Destination).first().id
    ingested = ingest(app, source_id, suffix="dry1")
    app.queue.enqueue(ingested.message_id, [Route(destination_id, "channel_post")])

    bot, sent = _bot(app)
    asyncio.run(
        bot.handle_update(
            {"message": {"chat": {"id": 1}, "from": {"id": 1}, "text": "/dryrun"}}
        )
    )
    assert "پیش‌نمایش ارسال" in sent[-1]
    assert "→" in sent[-1]


def test_addsource_without_argument_shows_example(app):
    bot, sent = _bot(app)
    asyncio.run(
        bot.handle_update(
            {"message": {"chat": {"id": 1}, "from": {"id": 1}, "text": "/addsource"}}
        )
    )
    assert "مثال" in sent[-1]


def test_start_sends_fresh_glass_menu(app):
    bot = AdminBot("token", [5836011436], app, panel_url="http://127.0.0.1:8765/")
    captured: dict = {}

    async def fake_send(chat_id, text, reply_markup=None, parse_mode=None):
        captured["text"] = text
        captured["markup"] = reply_markup

    bot.send = fake_send  # type: ignore[method-assign]
    asyncio.run(
        bot.handle_update(
            {
                "message": {
                    "chat": {"id": 5836011436},
                    "from": {"id": 5836011436},
                    "text": "/start",
                }
            }
        )
    )
    assert "کنترل‌پنل مدیریت کل" in captured["text"]
    buttons = [b for row in captured["markup"]["inline_keyboard"] for b in row]
    assert any(b.get("callback_data") == "adm:status" for b in buttons) is False
    assert any(b.get("callback_data") == "adm:monitor" for b in buttons)
    assert any(b.get("callback_data") == "adm:plans" for b in buttons)


def test_register_commands_replaces_bot_menu(app):
    bot = AdminBot("token", [5836011436], app)
    calls: list[tuple[str, dict]] = []

    def fake_call(method, payload):
        calls.append((method, payload))
        return {"ok": True, "result": True}

    bot._call = fake_call  # type: ignore[method-assign]
    asyncio.run(bot.register_commands(strict=True))

    methods = [method for method, _ in calls]
    assert "setMyCommands" in methods
    assert "setChatMenuButton" in methods
    default = (
        payload
        for method, payload in calls
        if method == "setMyCommands" and payload["scope"] == {"type": "default"}
    )
    public = [row["command"] for row in next(default)["commands"]]
    # The default scope is what every ordinary user sees: no admin commands.
    assert public == ["start", "help", "menu"]
    assert "pause" not in public and "addadmin" not in public
    scoped = next(
        payload
        for method, payload in calls
        if method == "setMyCommands"
        and payload["scope"] == {"type": "chat", "chat_id": 5836011436}
    )
    owner_commands = [row["command"] for row in scoped["commands"]]
    assert "pause" in owner_commands and "addadmin" in owner_commands
    button = next(p for m, p in calls if m == "setChatMenuButton")
    assert button["menu_button"] == {"type": "commands"}


# ------------------------------------------------------- Help Us promo reward


def _public_bot(app=None) -> tuple[AdminBot, list[tuple[str, dict | None]]]:
    """An AdminBot whose only admin is id 1; id 2 is an ordinary helper."""
    bot = AdminBot("token", [1], app if app is not None else object())
    sent: list[tuple[str, dict | None]] = []

    async def fake_send(chat_id, text, reply_markup=None, parse_mode=None):
        sent.append((text, reply_markup))

    bot.send = fake_send  # type: ignore[method-assign]
    _fake_gate(bot)
    return bot, sent


def _help_callback(bot: AdminBot, user_id: int = 2) -> None:
    answered: list[str] = []

    async def fake_answer(callback_id, text):
        answered.append(text)

    bot._answer = fake_answer  # type: ignore[method-assign]
    asyncio.run(
        bot.handle_update(
            {
                "callback_query": {
                    "id": "cb-help",
                    "from": {"id": user_id},
                    "message": {"chat": {"id": user_id}},
                    "data": "h:help",
                }
            }
        )
    )


def test_help_us_button_opens_the_cooperation_module_for_any_user(app):
    from mpp.admin.bot import HELP_PROMO_CODE

    bot, sent = _public_bot(app)
    # /start opens the brand hub now; the customer funnel is one tap inside it
    # («سامانه فورواردر»), so this test enters that funnel directly.
    asyncio.run(bot.control_panel.start(2, 2, user={"id": 2}))
    # The greeting is the branded welcome; the name prompt follows it.
    assert any("خوش آمدید" in text for text, _markup in sent)
    assert "نام و نام خانوادگی" in sent[-1][0]

    # Complete the identity gate, then /start reaches the normal funnel and
    # still carries the public help button.
    from mpp.database.models import Customer

    with app.db.session() as session:
        customer = session.query(Customer).filter(Customer.telegram_user_id == "2").one()
        customer_id = customer.id
    app.customers.update_profile(
        customer_id, full_name="علی رضایی", phone_number="+989120000002"
    )
    asyncio.run(bot.control_panel.start(2, 2, user={"id": 2}))
    text, markup = sent[-1]
    assert "اتصال و مدیریت ۲ ربات" in text
    buttons = [b for row in (markup or {})["inline_keyboard"] for b in row]
    assert any(b["callback_data"] == "h:help" for b in buttons)

    _help_callback(bot)
    # Every chat - buyer or not - enters the cooperation module, and the
    # reference code is never handed out before any group was completed.
    welcome = next(text for text, _ in sent if "🤝 همکاری با ما" in text)
    assert "ربات تلگرام نمی‌تواند ربات دیگری را" in welcome
    assert HELP_PROMO_CODE not in welcome
    buttons = [
        b for row in sent[-1][1]["inline_keyboard"] for b in row
    ]
    assert any(b["callback_data"] == "co:start" for b in buttons)
    assert any(b["callback_data"] == "co:guide" for b in buttons)
    assert any(b["callback_data"] == "co:contact" for b in buttons)


def test_help_us_without_the_helper_service_still_explains_the_deal():
    # No App at all: the welcome is static and still explains the real limit,
    # and no group link is promised or handed out.
    from mpp.admin.bot import HELP_PROMO_CODE

    bot, sent = _public_bot()
    _help_callback(bot)
    text, markup = sent[-1]
    assert "همکاری" in text
    assert "یک گروه" in text
    assert HELP_PROMO_CODE not in text
    buttons = [b for row in (markup or {})["inline_keyboard"] for b in row]
    assert any(b["callback_data"] == "co:start" for b in buttons)


def test_promo_code_is_a_reference_not_a_coupon(app):
    from mpp.admin.bot import HELP_PROMO_CODE, HELP_US_TEXT, helper_finished_text

    # Same code for everyone, no balance, no expiry, no redemption calls.
    assert HELP_PROMO_CODE == "HELP-2026"
    assert HELP_US_TEXT.endswith("ممنون از اعتمادت و همراهیت ❤️")
    assert "درصد" not in HELP_US_TEXT and "درصدی" not in HELP_US_TEXT

    # The legacy HELP-2026 reward text is documentation now: the cooperation
    # module hands out work, and only a completed group earns the code.
    assert HELP_US_TEXT.startswith("🎁")
    assert HELP_PROMO_CODE in HELP_US_TEXT
    assert HELP_PROMO_CODE in helper_finished_text()


def test_help_us_reward_leaves_destination_data_untouched(app):
    from mpp.database import Delivery

    with app.db.session() as session:
        before = session.query(Delivery).count()
    destinations_before = len(app.destinations_overview())

    bot, _ = _public_bot(app)
    asyncio.run(
        bot.handle_update(
            {"message": {"chat": {"id": 2}, "from": {"id": 2}, "text": "/start help"}}
        )
    )
    with app.db.session() as session:
        assert session.query(Delivery).count() == before
    assert len(app.destinations_overview()) == destinations_before


def test_any_user_can_volunteer_and_gets_group_tasks(app):
    from mpp.database.models import Account, Bot, Destination

    with app.db.session() as session:
        # Only this group may be handed out.
        session.query(Destination).delete()
        account = Account(platform="telegram", label="helper-bot", kind="bot")
        session.add(account)
        session.flush()
        session.add(Bot(account_id=account.id, username="owner_bot", bot_user_id="777"))
        session.add(
            Destination(
                platform="telegram",
                external_id="@helper_group",
                title="گروه همکاری",
                assigned_account_id=account.id,
                invite_link="https://t.me/+invite",
                enabled=True,
                helper_pool=True,
            )
        )
        session.commit()

    bot, sent = _public_bot(app)
    bot._answer = lambda *_: asyncio.sleep(0)  # type: ignore[method-assign]
    asyncio.run(
        bot.handle_update(
            {
                "callback_query": {
                    "id": "cb-join",
                    "from": {"id": 555, "username": "volunteer", "first_name": "داوطلب"},
                    "message": {"chat": {"id": 555}},
                    "data": "h:join",
                }
            }
        )
    )
    text, markup = next(item for item in sent if "گروه همکاری" in item[0])
    assert "owner_bot" in text and "https://t.me/+invite" in text
    buttons = [b["callback_data"] for row in markup["inline_keyboard"] for b in row]
    done_button = next(data for data in buttons if data.startswith("h:done:"))

    helper = app.helpers.list_helpers()[0]
    assert helper["telegram_user_id"] == "555"
    assert helper["full_name"] == "داوطلب"
    task = app.helpers.open_tasks(helper["id"])[0]
    assert task["status"] == "assigned"

    asyncio.run(
        bot.handle_update(
            {
                "callback_query": {
                    "id": "cb-done",
                    "from": {"id": 555},
                    "message": {"chat": {"id": 555}},
                    "data": done_button,
                }
            }
        )
    )
    assert "ثبت شد" in sent[-1][0]
    assert app.helpers.open_tasks(helper["id"])[0]["status"] == "bot_add_attempted"


def test_more_tasks_is_refused_until_the_open_batch_is_verified(app):
    from mpp.database.models import Account, Bot, Destination

    with app.db.session() as session:
        session.query(Destination).delete()
        account = Account(platform="telegram", label="helper-bot", kind="bot")
        session.add(account)
        session.flush()
        session.add(Bot(account_id=account.id, username="owner_bot", bot_user_id="777"))
        for index in ("first", "second", "third", "fourth", "fifth", "sixth"):
            session.add(
                Destination(
                    platform="telegram",
                    external_id=f"@{index}_group",
                    title=f"گروه {index}",
                    assigned_account_id=account.id,
                    enabled=True,
                    helper_pool=True,
                )
            )
        session.commit()

    bot, sent = _public_bot(app)
    bot._answer = lambda *_: asyncio.sleep(0)  # type: ignore[method-assign]
    asyncio.run(
        bot.handle_update(
            {
                "callback_query": {
                    "id": "cb-join",
                    "from": {"id": 777, "first_name": "داوطلب"},
                    "message": {"chat": {"id": 777}},
                    "data": "h:join",
                }
            }
        )
    )
    helper = app.helpers.list_helpers()[0]
    open_tasks = app.helpers.open_tasks(helper["id"])
    assert len(open_tasks) == 5

    asyncio.run(
        bot.handle_update(
            {
                "callback_query": {
                    "id": "cb-more",
                    "from": {"id": 777},
                    "message": {"chat": {"id": 777}},
                    "data": "h:more",
                }
            }
        )
    )
    assert "وظیفهٔ باز" in sent[-1][0]
    assert len(app.helpers.open_tasks(helper["id"])) == 5

    for task in open_tasks:
        app.helpers.set_task_status(task["id"], "verified", actor="test")

    asyncio.run(
        bot.handle_update(
            {
                "callback_query": {
                    "id": "cb-more-2",
                    "from": {"id": 777},
                    "message": {"chat": {"id": 777}},
                    "data": "h:more",
                }
            }
        )
    )
    assert "وظیفهٔ باز" not in sent[-1][0]
    assert len(app.helpers.open_tasks(helper["id"])) == 1
    assert "گروه sixth" in sent[-1][0]


def _press(bot: AdminBot, user_id: int, data: str) -> None:
    asyncio.run(
        bot.handle_update(
            {
                "callback_query": {
                    "id": f"cb-{data}",
                    "from": {"id": user_id},
                    "message": {"chat": {"id": user_id}},
                    "data": data,
                }
            }
        )
    )


def test_verified_five_hands_out_the_next_five_and_then_the_code(app):
    """The bot checks the five groups itself; only then does the next batch come."""
    from mpp.admin.bot import HELP_PROMO_CODE
    from mpp.database.models import Account, Destination

    with app.db.session() as session:
        session.query(Destination).delete()
        account = Account(platform="mock", label="helper-bot", kind="bot")
        session.add(account)
        session.flush()
        for index in range(10):
            session.add(
                Destination(
                    platform="mock",
                    external_id=f"@mock_helper_{index}",
                    title=f"گروه {index}",
                    assigned_account_id=account.id,
                    enabled=True,
                    helper_pool=True,
                )
            )
        session.commit()

    bot, sent = _public_bot(app)
    bot._answer = lambda *_: asyncio.sleep(0)  # type: ignore[method-assign]
    # h:help now opens the cooperation module; the legacy HELP-2026 batch
    # queue is still reachable from its own button, so this test keeps using it.
    _press(bot, 424242, "h:join")

    helper = app.helpers.list_helpers()[0]
    first = app.helpers.open_tasks(helper["id"])
    assert len(first) == 5
    assert any("گروه 0" in text for text, _ in sent)

    for task in first:
        _press(bot, 424242, f"h:done:{task['id']}")

    second = app.helpers.open_tasks(helper["id"])
    assert len(second) == 5
    assert not {t["id"] for t in second} & {t["id"] for t in first}
    assert "مرحلهٔ 2" in sent[-1][0]

    for task in second:
        _press(bot, 424242, f"h:done:{task['id']}")

    assert HELP_PROMO_CODE in sent[-1][0]
    assert app.helpers.open_tasks(helper["id"]) == []


def test_a_missing_bot_keeps_the_task_open_and_gets_no_new_batch(app):
    from mpp.database.models import Account, Destination, HelperTask

    with app.db.session() as session:
        session.query(Destination).delete()
        account = Account(platform="mock", label="helper-bot", kind="bot")
        session.add(account)
        session.flush()
        for index in range(6):
            session.add(
                Destination(
                    platform="mock",
                    external_id=f"@mock_missing_{index}:denied",
                    title=f"گروه ناموفق {index}",
                    assigned_account_id=account.id,
                    enabled=True,
                    helper_pool=True,
                )
            )
        session.commit()

    bot, sent = _public_bot(app)
    bot._answer = lambda *_: asyncio.sleep(0)  # type: ignore[method-assign]
    _press(bot, 515151, "h:join")

    helper = app.helpers.list_helpers()[0]
    tasks = app.helpers.open_tasks(helper["id"])
    assert len(tasks) == 5

    _press(bot, 515151, f"h:done:{tasks[0]['id']}")

    assert "تأیید نشد" in sent[-1][0]
    assert len(app.helpers.open_tasks(helper["id"])) == 5
    with app.db.session() as session:
        assert session.get(HelperTask, tasks[0]["id"]).status == "bot_add_attempted"
        assert session.get(HelperTask, tasks[0]["id"]).last_error


def test_a_helper_can_only_change_their_own_task(app):
    import pytest

    from mpp.customers.helpers import HelperError

    helper = app.helpers.register("555", actor="test")
    other = app.helpers.register("666", actor="test")
    with app.db.session() as session:
        from mpp.database.models import Destination, HelperTask

        destination = Destination(platform="telegram", external_id="@x", title="x")
        session.add(destination)
        session.flush()
        task = HelperTask(helper_id=helper["id"], destination_id=destination.id,
                          status="assigned")
        session.add(task)
        session.commit()
        task_id = task.id
    result = app.helpers.mark_task("555", task_id, actor="test")
    assert result["status"] == "bot_add_attempted"
    with pytest.raises(HelperError):
        app.helpers.mark_task("666", task_id, actor="test")
    assert app.helpers.open_tasks(other["id"]) == []


def test_non_admin_commands_are_still_rejected(app):
    bot, sent = _public_bot(app)
    asyncio.run(
        bot.handle_update(
            {"message": {"chat": {"id": 2}, "from": {"id": 2}, "text": "/pause"}}
        )
    )
    assert "۲ ربات" in sent[-1][0]
    assert app.state.is_global_stop() is False


def test_owner_fixes_a_group_identifier_with_one_plain_message(app):
    """Needs-fix queue -> one message from the owner -> the group is usable."""
    from mpp.cooperation.models import CooperationGroup

    with app.db.session() as session:
        group = CooperationGroup(
            platform="telegram", external_id="broken-1", title="گروه خراب",
            invite_link="", enabled=True, status="needs_review",
            source="panel", id_kind="unknown",
        )
        session.add(group)
        session.commit()
        group_id = int(group.id)

    app.cooperation.set_pending_fix("1", group_id)
    bot, sent = _bot(app)
    asyncio.run(
        bot.handle_update(
            {
                "message": {
                    "chat": {"id": 1},
                    "from": {"id": 1},
                    "text": "@good_group",
                }
            }
        )
    )

    assert any("قابل بررسی" in text for text in sent)
    with app.db.session() as session:
        fixed = session.get(CooperationGroup, group_id)
    assert fixed.external_id == "@good_group"
    assert fixed.id_kind == "username"
    assert app.cooperation.pending_fix("1") is None


def test_owner_help_lists_the_real_commands_and_panel_button(app):
    bot = AdminBot("token", [1], app)
    captured: dict = {}

    async def fake_send(chat_id, text, reply_markup=None, parse_mode=None):
        captured["text"] = text
        captured["markup"] = reply_markup

    bot.send = fake_send  # type: ignore[method-assign]
    asyncio.run(
        bot.handle_update(
            {"message": {"chat": {"id": 1}, "from": {"id": 1}, "text": "/help"}}
        )
    )
    text = captured["text"]
    assert "راهنمای" in text
    for command in ("/start", "/status", "/pause", "/hub"):
        assert command in text, command
    buttons = [b for row in captured["markup"]["inline_keyboard"] for b in row]
    assert any(b.get("callback_data") == "adm:home" for b in buttons)


def test_visitor_help_is_a_practical_guide_with_commands(app):
    bot = AdminBot("token", [1], app)
    sent: list[tuple[str, dict | None]] = []

    async def fake_send(chat_id, text, reply_markup=None, parse_mode=None):
        sent.append((text, reply_markup))

    bot.send = fake_send  # type: ignore[method-assign]
    _fake_gate(bot)
    asyncio.run(
        bot.handle_update(
            {"message": {"chat": {"id": 2}, "from": {"id": 2}, "text": "/help"}}
        )
    )
    text, markup = sent[-1]
    assert "راهنما" in text and "دستورها" in text
    for command in ("/start", "/plans", "/status", "/help"):
        assert command in text, command
    assert "پشتیبانی" in text
    assert "کنترل‌پنل مدیریت" not in text
    buttons = [b for row in markup["inline_keyboard"] for b in row]
    assert any(b.get("url") for b in buttons)


def test_plain_text_fallback_guides_the_owner_instead_of_only_the_panel(app):
    bot, sent = _bot(app)
    asyncio.run(
        bot.handle_update(
            {"message": {"chat": {"id": 1}, "from": {"id": 1}, "text": "12345"}}
        )
    )
    assert any("متوجه نشدم" in text and "/help" in text for text in sent)
    assert any("کنترل‌پنل مدیریت کل" in text for text in sent)


def test_plain_greeting_gets_a_welcome_and_the_commands(app):
    for greeting in ("سلام", "Hello 123 😊", "سلام"):
        bot, sent = _bot(app)
        asyncio.run(
            bot.handle_update(
                {"message": {"chat": {"id": 1}, "from": {"id": 1}, "text": greeting}}
            )
        )
        assert any("سلام" in text and "/help" in text for text in sent), greeting
        assert any("کنترل‌پنل مدیریت کل" in text for text in sent), greeting


def test_long_unrelated_text_gets_the_fallback_not_only_the_panel(app):
    bot, sent = _bot(app)
    asyncio.run(
        bot.handle_update(
            {
                "message": {
                    "chat": {"id": 1},
                    "from": {"id": 1},
                    "text": "تست متن طولانی " * 40,
                }
            }
        )
    )
    assert any("متوجه نشدم" in text for text in sent)
    assert any("/start" in text and "/dl" in text for text in sent)


def test_owner_scope_is_not_downgraded_when_the_owner_is_also_a_bot_admin(app):
    created = app.bots.add(
        "assistant", "123456:AAbbCCddEEffGG", actor="test",
        verification={"ok": True, "username": "assistant"},
    )
    account_id = int(created["id"])
    app.bot_admins.add(account_id, "1")
    bot = AdminBot("123456:AAbbCCddEEffGG", [1], app, account_id=account_id)
    calls: list[tuple[str, dict]] = []

    def fake_call(method, payload):
        calls.append((method, payload))
        return {"ok": True, "result": True}

    bot._call = fake_call  # type: ignore[method-assign]
    asyncio.run(bot.register_commands(strict=True))
    scoped = [
        payload for method, payload in calls
        if method == "setMyCommands" and payload["scope"] == {"type": "chat", "chat_id": 1}
    ]
    assert len(scoped) == 1
    commands = [row["command"] for row in scoped[0]["commands"]]
    assert "pause" in commands and "addadmin" in commands
