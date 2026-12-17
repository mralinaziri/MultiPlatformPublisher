from __future__ import annotations

import asyncio

from mpp.admin import AdminBot
from mpp.database.models import AuditLog, Customer, PaymentReceipt

ADMIN = 1
CUSTOMER = 2
CARD = "6037991234567890"


def _bot(app, admin_ids=(ADMIN,)):
    bot = AdminBot("token", list(admin_ids), app)
    bot.sent = []
    bot.edits = []
    bot.answers = []
    bot.photos = []
    bot.captions = []
    bot.files = []
    bot.alerts = []

    async def fake_send(chat_id, text, reply_markup=None, parse_mode=None):
        bot.sent.append((chat_id, text, reply_markup))
        return len(bot.sent)

    async def fake_edit(chat_id, message_id, text, reply_markup=None, parse_mode=None):
        bot.edits.append((text, reply_markup))
        return True

    async def fake_send_photo(chat_id, photo, caption="", reply_markup=None):
        bot.photos.append((chat_id, photo, caption, reply_markup))
        return len(bot.photos)

    async def fake_edit_caption(chat_id, message_id, caption, reply_markup=None):
        bot.captions.append((caption, reply_markup))
        return True

    async def fake_answer(callback_id, text, **kwargs):
        bot.answers.append(text)
        bot.alerts.append(bool(kwargs.get("alert")))

    async def fake_delete(chat_id, message_id):
        return None

    def fake_save_file(file_id, directory, name="receipt"):
        bot.files.append((file_id, str(directory), name))
        return str(directory) + "/" + name + ".jpg"

    bot.send = fake_send  # type: ignore[method-assign]
    bot.edit_message = fake_edit  # type: ignore[method-assign]
    bot.send_photo = fake_send_photo  # type: ignore[method-assign]
    bot.edit_caption = fake_edit_caption  # type: ignore[method-assign]
    bot._answer = fake_answer  # type: ignore[method-assign]
    bot.delete_message = fake_delete  # type: ignore[method-assign]
    bot.save_file = fake_save_file  # type: ignore[method-assign]
    # The forced-channel gate is Telegram's, not ours: never call getChatMember
    # from a test (a fake token only burns a network timeout). Admin tests use
    # the channel policy in ``app.onboarding`` instead.
    bot.membership.check = lambda *args, **kwargs: True  # type: ignore[method-assign]
    return bot


def _message(bot, user_id, text, message_id=50):
    asyncio.run(
        bot.handle_update(
            {
                "message": {
                    "message_id": message_id,
                    "chat": {"id": user_id},
                    "from": {"id": user_id, "username": "ali", "first_name": "علی"},
                    "text": text,
                }
            }
        )
    )


def _photo(bot, user_id, file_id="FILE-1", message_id=70, document=None):
    payload = {
        "message_id": message_id,
        "chat": {"id": user_id},
        "from": {"id": user_id, "username": "ali", "first_name": "علی"},
    }
    if document is not None:
        payload["document"] = document
    else:
        payload["photo"] = [{"file_id": file_id, "file_unique_id": "U1"}]
    asyncio.run(bot.handle_update({"message": payload}))


def _callback(bot, user_id, data, message_id=60):
    asyncio.run(
        bot.handle_update(
            {
                "callback_query": {
                    "id": "cb1",
                    "from": {"id": user_id},
                    "data": data,
                    "message": {"message_id": message_id, "chat": {"id": user_id}},
                }
            }
        )
    )


def _flat(markup):
    return [
        button
        for row in (markup or {}).get("inline_keyboard", [])
        for button in row
    ]


def _customer(app, user_id=CUSTOMER):
    with app.db.session() as session:
        return (
            session.query(Customer)
            .filter(Customer.telegram_user_id == str(user_id))
            .one()
        )


def _complete_profile(app, user_id=CUSTOMER) -> None:
    customer = _customer(app, user_id)
    app.customers.update_profile(
        int(customer.id), full_name="مشتری تست", phone_number="+989120000002",
        actor="test",
    )


def _audit_actions(app):
    with app.db.session() as session:
        return [row.action for row in session.query(AuditLog).all()]


def _bypass_onboarding(app, user_id=CUSTOMER):
    """Test shortcut: the money flow is independent of the two-bot step."""
    with app.db.session() as session:
        row = (
            session.query(Customer)
            .filter(Customer.telegram_user_id == str(user_id))
            .one()
        )
        row.onboarding_required = False
        session.commit()


def _enter_funnel(bot, user_id=CUSTOMER):
    """The funnel lives inside the brand hub now; enter it with the profile."""
    asyncio.run(
        bot.control_panel.start(
            user_id, user_id,
            user={"id": user_id, "username": "ali", "first_name": "علی"},
        )
    )


def _signup_and_pick_plan(app, user_id=CUSTOMER):
    bot = _bot(app)
    app.payments.save_settings(card_number=CARD, card_owner="علی رضایی")
    # The funnel now sits inside the brand hub («سامانه فورواردر»).
    _enter_funnel(bot, user_id)
    _bypass_onboarding(app, user_id)
    _callback(bot, user_id, "cust:plan:basic")
    _callback(bot, user_id, "cust:plan:pay:basic")
    return bot


def test_new_user_is_registered_and_starts_at_the_bot_step(app):
    bot = _bot(app)
    _enter_funnel(bot)
    # The branded welcome comes first; the registration prompt is the last
    # message (the name is already known from Telegram, so it asks for a phone).
    assert any("خوش آمدید" in item[1] for item in bot.sent)
    assert "ثبت‌نام" in bot.sent[-1][1]
    _complete_profile(app)
    _enter_funnel(bot)
    text, markup = bot.sent[-1][1:]
    # Funnel inversion: registration is automatic, but plans stay locked
    # until the two bots are attached (channel policy is off in tests).
    assert "اتصال و مدیریت ۲ ربات" in text
    assert any(b.get("callback_data") == "cust:onb:slot:1" for b in _flat(markup))
    assert not any("cust:plan:" in (b.get("callback_data") or "") for b in _flat(markup))
    customer = _customer(app)
    assert customer.status == "pending_payment"
    assert customer.telegram_username == "ali"
    assert customer.onboarding_required is True


def test_channel_gate_blocks_plans_until_membership(app):
    from mpp.customers.onboarding import POLICY_KEY

    app.onboarding._setting_set(
        POLICY_KEY,
        {"enabled": True, "chat_ref": "@official", "verifier_account_id": 1},
    )
    bot = _bot(app)
    _enter_funnel(bot)
    _complete_profile(app)
    _enter_funnel(bot)
    text, markup = bot.sent[-1][1:]
    assert "عضویت در کانال رسمی" in text
    assert any(b.get("callback_data") == "cust:channelcheck" for b in _flat(markup))
    _callback(bot, CUSTOMER, "cust:plans")
    # The guard sends the gate again instead of the plan list.
    assert "عضویت در کانال رسمی" in bot.edits[-1][0]
    assert not any("cust:plan:basic" == (b.get("callback_data") or "") for b in _flat(bot.edits[-1][1]))


def test_schema_records_the_payment_receipts_migration(app):
    from mpp.database.migrations import pending_versions

    assert pending_versions(app.db.engine) == []


def test_payment_screen_shows_card_and_enters_receipt_state(app):
    bot = _signup_and_pick_plan(app)
    text, markup = bot.edits[-1]
    # One LTR, tap-to-copy run (never space-separated groups: RTL reorders them).
    assert "<code>6037991234567890</code>" in text
    assert "6037 9912" not in text
    assert "صاحب حساب: علی رضایی" in text
    assert "مبلغ قابل واریز: 4,000,000 تومان" in text
    assert any(b.get("callback_data") == "cust:plans" for b in _flat(markup))
    assert bot.control_panel.pending(CUSTOMER)["kind"] == "receipt"


def test_receipt_is_stored_and_forwarded_to_admin(app):
    bot = _signup_and_pick_plan(app)
    _photo(bot, CUSTOMER, file_id="FILE-9")
    with app.db.session() as session:
        receipt = session.query(PaymentReceipt).one()
        assert receipt.status == "pending"
        assert receipt.plan_code == "basic"
        assert receipt.amount_toman == 4_000_000
        assert receipt.file_id == "FILE-9"
        assert receipt.telegram_user_id == str(CUSTOMER)
        receipt_id = receipt.id
    assert bot.files and bot.files[0][0] == "FILE-9"
    assert any("رسید شما با موفقیت دریافت شد" in text for _chat, text, _markup in bot.sent)
    # The owner got the picture plus both decision buttons.
    assert bot.photos and bot.photos[0][0] == ADMIN
    callbacks = [b.get("callback_data") for b in _flat(bot.photos[0][3])]
    assert f"adm:pay:ok:{receipt_id}" in callbacks
    assert f"adm:pay:no:{receipt_id}" in callbacks
    assert "در انتظار بررسی" in bot.photos[0][2]
    # The state is consumed so a second photo is not silently queued.
    assert bot.control_panel.pending(CUSTOMER) is None


def test_second_receipt_is_refused_while_one_is_pending(app):
    bot = _signup_and_pick_plan(app)
    _photo(bot, CUSTOMER, file_id="FILE-1", message_id=71)
    _callback(bot, CUSTOMER, "cust:plan:pay:basic")
    assert "هنوز در صف بررسی است" in bot.edits[-1][0]
    with app.db.session() as session:
        assert session.query(PaymentReceipt).count() == 1


def test_admin_home_shows_live_pending_count(app):
    bot = _signup_and_pick_plan(app)
    _photo(bot, CUSTOMER, file_id="FILE-1")
    _message(bot, ADMIN, "/start")
    buttons = _flat(bot.sent[-1][2])
    labels = [button["text"] for button in buttons]
    assert any("صف بررسی و تایید (1)" in label for label in labels)


def test_approve_activates_plan_and_sends_onboarding(app):
    bot = _signup_and_pick_plan(app)
    _photo(bot, CUSTOMER, file_id="FILE-1")
    with app.db.session() as session:
        receipt_id = session.query(PaymentReceipt).one().id

    _callback(bot, ADMIN, f"adm:pay:ok:{receipt_id}")
    assert any("تایید شد" in caption for caption, _markup in bot.captions)
    assert bot.answers[-1] == "✅"

    with app.db.session() as session:
        receipt = session.get(PaymentReceipt, receipt_id)
        assert receipt.status == "approved"
        assert receipt.decided_by.startswith("manager:")
        customer = session.get(Customer, receipt.customer_id)
        assert customer.status == "active"
        assert customer.plan_code == "basic"
        assert customer.group_limit == 30
        assert customer.subscription_expires_at is not None
        assert customer.onboarding_required is True
        assert customer.onboarding_state == "incomplete"

    congrats = [
        sent for sent in bot.sent
        if sent[0] == str(CUSTOMER) and "پرداخت شما تأیید شد" in sent[1]
    ]
    assert congrats
    callbacks = [b.get("callback_data") for b in _flat(congrats[-1][2])]
    assert "cust:source" in callbacks

    actions = _audit_actions(app)
    assert "payment_receipt_approved" in actions
    assert "customer_payment_activated" in actions


def test_twelve_month_plan_can_be_bought_and_renewed(app):
    from datetime import datetime

    plan = app.plans.get("basic-12m")
    assert plan is not None
    assert (plan["price_toman"], plan["group_limit"], plan["duration_days"]) == (
        36_000_000, 30, 365,
    )
    customer = app.payments.ensure_customer(str(CUSTOMER))
    first = app.payments.create_receipt(
        int(customer["id"]),
        "basic-12m",
        plan["price_toman"],
        file_id="FILE-12M-1",
        telegram_user_id=str(CUSTOMER),
        source_account_id=1,
    )
    decided = app.payments.decide(int(first["id"]), approve=True, actor="manager:test")
    assert decided["receipt"]["status"] == "approved"
    with app.db.session() as session:
        row = session.get(Customer, int(customer["id"]))
        assert row.plan_code == "basic-12m"
        assert int(row.group_limit) == 30
        expires_first = row.subscription_expires_at
    assert expires_first is not None
    remaining = expires_first - datetime.now(expires_first.tzinfo)
    assert 364 <= remaining.days <= 365

    second = app.payments.create_receipt(
        int(customer["id"]),
        "basic-12m",
        plan["price_toman"],
        file_id="FILE-12M-2",
        telegram_user_id=str(CUSTOMER),
        source_account_id=1,
    )
    app.payments.decide(int(second["id"]), approve=True, actor="manager:test")
    with app.db.session() as session:
        expires_second = session.get(Customer, int(customer["id"])).subscription_expires_at
    assert (expires_second - expires_first).days == 365


def test_reject_keeps_customer_pending_and_offers_retry(app):
    bot = _signup_and_pick_plan(app)
    _photo(bot, CUSTOMER, file_id="FILE-1")
    with app.db.session() as session:
        receipt_id = session.query(PaymentReceipt).one().id

    _callback(bot, ADMIN, f"adm:pay:no:{receipt_id}")
    assert any("رد شد" in caption for caption, _markup in bot.captions)
    with app.db.session() as session:
        receipt = session.get(PaymentReceipt, receipt_id)
        assert receipt.status == "rejected"
        customer = session.get(Customer, receipt.customer_id)
        assert customer.status == "pending_payment"
        assert customer.plan_code is None

    rejection = [
        sent for sent in bot.sent
        if sent[0] == str(CUSTOMER) and "مورد تایید قرار نگرفت" in sent[1]
    ]
    assert rejection
    callbacks = [b.get("callback_data") for b in _flat(rejection[-1][2])]
    assert "cust:plan:pay:basic" in callbacks
    assert "payment_receipt_rejected" in _audit_actions(app)


def test_non_admin_cannot_approve_a_receipt(app):
    bot = _signup_and_pick_plan(app)
    _photo(bot, CUSTOMER, file_id="FILE-1")
    with app.db.session() as session:
        receipt_id = session.query(PaymentReceipt).one().id

    _callback(bot, CUSTOMER, f"adm:pay:ok:{receipt_id}")
    assert bot.answers[-1] == "⛔ دسترسی غیرمجاز"
    assert bot.alerts[-1] is True
    with app.db.session() as session:
        assert session.get(PaymentReceipt, receipt_id).status == "pending"


def test_admin_can_set_card_details_from_the_bot(app):
    bot = _bot(app)
    _message(bot, ADMIN, "/start")
    _callback(bot, ADMIN, "adm:paycfg")
    assert "تنظیمات پرداخت کارت‌به‌کارت" in bot.edits[-1][0]

    _callback(bot, ADMIN, "adm:paycfg:edit")
    _message(bot, ADMIN, "6037-9912-3456-7890 | علی رضایی | مبلغ را دقیق واریز کنید", message_id=80)
    settings = app.payments.settings()
    assert settings["card_number"] == CARD
    assert settings["card_owner"] == "علی رضایی"
    assert "دقیق" in settings["instructions"]
    assert any("ذخیره شد" in text for _chat, text, _markup in bot.sent)


def test_image_document_is_accepted_as_a_receipt(app):
    bot = _signup_and_pick_plan(app)
    _photo(
        bot, CUSTOMER, message_id=72,
        document={
            "file_id": "DOC-1",
            "file_unique_id": "D1",
            "mime_type": "image/png",
            "file_name": "receipt.png",
        },
    )
    with app.db.session() as session:
        assert session.query(PaymentReceipt).one().file_id == "DOC-1"
