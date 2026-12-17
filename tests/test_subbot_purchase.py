"""Buying inside a sub-bot: plan -> card -> receipt to the owner -> decision.

The sale never leaves the bot the customer talks to, and the bot itself never
approves anything: the picture is stored as ``pending`` and only the owner's
approval activates a plan.
"""

from __future__ import annotations

import asyncio
import json

from mpp.admin.control_panel import ControlPanel
from mpp.sub_bots import (
    arm_payment,
    clear_payment,
    default_config,
    handle_update,
    payment_prompt,
    plans_view,
    validate_config,
)

CARD = "6104337812345678"
BUYER = 555
ACCOUNT = 7


class Recorder:
    """Records Bot API calls instead of touching Telegram."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, method: str, fields: dict | None = None) -> dict:
        self.calls.append((method, dict(fields or {})))
        return {"ok": True, "result": {"message_id": 1}}

    def texts(self) -> list[str]:
        return [
            fields.get("text", "")
            for method, fields in self.calls
            if method == "sendMessage"
        ]


class FakeAdminBot:
    """Stands in for the manager bot the receipt has to reach."""

    def __init__(self) -> None:
        self.cards: list[tuple[dict, str]] = []

    def send_receipt_card(self, receipt: dict, *, via: str = "") -> list[int]:
        self.cards.append((dict(receipt), via))
        return [1]


class FakePanelBot:
    def __init__(self, app) -> None:
        self.app = app
        self.sent: list[tuple[str, str]] = []

    async def send(self, chat_id, text, reply_markup=None, parse_mode=None):
        self.sent.append((str(chat_id), text))


def _config():
    # The membership gate would call getChatMember for every test message.
    config = default_config()
    config["require_membership"] = False
    return validate_config(config)


def _callback(data: str, user_id: int = BUYER) -> dict:
    return {
        "update_id": 1,
        "callback_query": {
            "id": "cb",
            "data": data,
            "from": {"id": user_id, "first_name": "سارا"},
            "message": {"message_id": 10, "chat": {"id": user_id, "type": "private"}},
        },
    }


def _photo_message(user_id: int = BUYER, chat_type: str = "private") -> dict:
    return {
        "update_id": 2,
        "message": {
            "message_id": 44,
            "chat": {"id": user_id, "type": chat_type},
            "from": {
                "id": user_id,
                "first_name": "سارا",
                "last_name": "محمدی",
                "username": "sara",
            },
            "photo": [
                {"file_id": "small", "file_unique_id": "u1"},
                {"file_id": "big", "file_unique_id": "u2"},
            ],
        },
    }


def _card_settings(app) -> None:
    app.payments.save_settings(card_number=CARD, card_owner="علی نظیری")


def test_every_listed_plan_is_a_buy_button(app):
    text, markup = plans_view(app)
    buttons = [cell for row in markup["inline_keyboard"] for cell in row]
    buy = [
        cell for cell in buttons
        if cell.get("callback_data", "").startswith("sb:buy:")
    ]
    assert buy, text
    assert any(cell["callback_data"] == "sb:buy:basic" for cell in buy)
    # All 16 active tiers are buyable, including the 12-month rows (v35).
    for code in ("basic-12m", "plus-12m", "pro-12m", "unlimited-12m"):
        assert any(cell["callback_data"] == f"sb:buy:{code}" for cell in buy), code
    assert "پشتیبانی" in buttons[-1]["text"]


def test_the_twelve_month_plan_button_arms_its_own_price(app):
    _card_settings(app)
    call = Recorder()
    handle_update(
        _config(), _callback("sb:buy:basic-12m"), call, app=app, account_id=ACCOUNT
    )
    body = call.texts()[-1]
    assert "۱۲ ماهه" in body
    assert "36,000,000" in body
    prompt = payment_prompt(ACCOUNT, BUYER)
    assert prompt is not None and prompt["plan"] == "basic-12m"
    assert prompt["amount"] == 36_000_000
    clear_payment(ACCOUNT, BUYER)


def test_choosing_a_plan_shows_the_card_and_arms_the_receipt(app):
    _card_settings(app)
    call = Recorder()
    handle_update(
        _config(), _callback("sb:buy:basic"), call, app=app, account_id=ACCOUNT
    )
    body = call.texts()[-1]
    assert "خرید" in body
    assert "6104 3378 1234 5678" in body
    assert "علی نظیری" in body
    assert "رسید" in body
    prompt = payment_prompt(ACCOUNT, BUYER)
    assert prompt is not None and prompt["plan"] == "basic"
    assert prompt["amount"] == int(app.plans.get("basic")["price_toman"])
    clear_payment(ACCOUNT, BUYER)


def test_without_a_configured_card_the_bot_asks_for_support(app):
    call = Recorder()
    handle_update(
        _config(), _callback("sb:buy:basic"), call, app=app, account_id=ACCOUNT
    )
    assert "تنظیم نشده" in call.texts()[-1]
    assert payment_prompt(ACCOUNT, BUYER) is None


def test_the_next_photo_becomes_a_pending_receipt_for_the_owner(app, monkeypatch):
    _card_settings(app)
    admin = FakeAdminBot()
    monkeypatch.setattr(app, "admin_bot", admin, raising=False)
    call = Recorder()
    handle_update(
        _config(), _callback("sb:buy:basic"), call, app=app, account_id=ACCOUNT
    )
    handle_update(
        _config(),
        _photo_message(),
        call,
        app=app,
        account_id=ACCOUNT,
        bot_username="atuoforw_bot",
    )
    receipts = app.payments.pending_receipts()
    assert len(receipts) == 1
    receipt = receipts[0]
    assert receipt["status"] == "pending"
    assert receipt["file_id"] == "big"
    assert receipt["source_account_id"] == ACCOUNT
    assert receipt["telegram_user_id"] == str(BUYER)
    assert admin.cards and admin.cards[0][0]["id"] == receipt["id"]
    assert admin.cards[0][1] == "atuoforw_bot"
    assert "رسید دریافت شد" in call.texts()[-1]
    # The chosen plan is consumed: the next picture is not another receipt.
    assert payment_prompt(ACCOUNT, BUYER) is None


def test_a_photo_without_a_chosen_plan_only_explains_the_steps(app, monkeypatch):
    monkeypatch.setattr(app, "admin_bot", FakeAdminBot(), raising=False)
    call = Recorder()
    handle_update(_config(), _photo_message(), call, app=app, account_id=ACCOUNT)
    assert "اول یک پلن" in call.texts()[-1]
    assert app.payments.pending_receipts() == []


def test_a_group_picture_is_never_treated_as_a_receipt(app, monkeypatch):
    monkeypatch.setattr(app, "admin_bot", FakeAdminBot(), raising=False)
    call = Recorder()
    handle_update(
        _config(), _photo_message(chat_type="group"), call, app=app, account_id=ACCOUNT
    )
    assert call.calls == []
    assert app.payments.pending_receipts() == []


def test_a_second_receipt_while_one_is_pending_is_refused(app, monkeypatch):
    _card_settings(app)
    monkeypatch.setattr(app, "admin_bot", FakeAdminBot(), raising=False)
    call = Recorder()
    handle_update(
        _config(), _callback("sb:buy:basic"), call, app=app, account_id=ACCOUNT
    )
    handle_update(_config(), _photo_message(), call, app=app, account_id=ACCOUNT)
    arm_payment(ACCOUNT, BUYER, {"code": "basic", "price_toman": 1_000})
    handle_update(_config(), _photo_message(), call, app=app, account_id=ACCOUNT)
    assert "در صف بررسی" in call.texts()[-1]
    assert len(app.payments.pending_receipts()) == 1


def test_the_owner_card_carries_the_photo_and_both_buttons(app, monkeypatch):
    from mpp.admin import AdminBot

    bot = AdminBot("token", [900], app)
    calls: list[tuple[str, dict]] = []

    def fake_call(method, fields=None, **kwargs):
        calls.append((method, dict(fields or {})))
        return {"ok": True, "result": {"message_id": 77}}

    monkeypatch.setattr(bot, "_call", fake_call)
    marked: list[tuple] = []
    monkeypatch.setattr(
        app.payments, "mark_admin_message", lambda *args, **kwargs: marked.append(args)
    )
    customer = app.payments.ensure_customer(str(BUYER))
    receipt = app.payments.create_receipt(
        int(customer["id"]),
        "basic",
        4_000_000,
        file_id="big",
        telegram_user_id=str(BUYER),
        full_name="سارا محمدی",
        source_account_id=ACCOUNT,
    )
    assert bot.send_receipt_card(receipt, via="atuoforw_bot") == [900]
    method, fields = calls[0]
    assert method == "sendPhoto" and fields["photo"] == "big"
    keyboard = json.loads(fields["reply_markup"])
    buttons = [cell for row in keyboard["inline_keyboard"] for cell in row]
    assert any(
        cell["callback_data"] == f"adm:pay:ok:{receipt['id']}" for cell in buttons
    )
    assert any(
        cell["callback_data"] == f"adm:pay:no:{receipt['id']}" for cell in buttons
    )
    assert "atuoforw_bot" in fields["caption"]
    assert marked and marked[0][0] == receipt["id"]


def test_the_decision_reaches_the_buyer_through_the_bot_they_used(app, monkeypatch):
    customer = app.payments.ensure_customer(str(BUYER))
    receipt = app.payments.create_receipt(
        int(customer["id"]),
        "basic",
        1_000,
        file_id="big",
        telegram_user_id=str(BUYER),
        source_account_id=ACCOUNT,
    )
    delivered: list[tuple] = []

    def fake_send_to(account_id, chat_id, text, markup=None):
        delivered.append((account_id, str(chat_id), text, markup))
        return True

    monkeypatch.setattr(app.sub_bots, "send_to", fake_send_to)
    bot = FakePanelBot(app)
    asyncio.run(ControlPanel(bot)._notify_receipt_customer(receipt, approve=True))
    assert delivered and delivered[0][0] == ACCOUNT
    assert "تایید شد" in delivered[0][2]
    # The manager bot is not used when the sub-bot delivered it.
    assert bot.sent == []


def test_the_manager_bot_is_the_fallback_when_the_sub_bot_cannot_send(app, monkeypatch):
    customer = app.payments.ensure_customer(str(BUYER))
    receipt = app.payments.create_receipt(
        int(customer["id"]),
        "basic",
        1_000,
        file_id="big",
        telegram_user_id=str(BUYER),
        source_account_id=ACCOUNT,
    )
    monkeypatch.setattr(app.sub_bots, "send_to", lambda *args, **kwargs: False)
    bot = FakePanelBot(app)
    asyncio.run(ControlPanel(bot)._notify_receipt_customer(receipt, approve=True))
    assert bot.sent and "تأیید شد" in bot.sent[0][1]
