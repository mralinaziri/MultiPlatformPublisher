"""Customer text must never break an HTML screen, and must not be double-escaped.

Two opposite mistakes are pinned here:

* a value interpolated into a ``parse_mode="HTML"`` message (plan name, card
  owner) is escaped, so ``<`` or ``&`` in it cannot swallow the rest of the
  screen or inject markup;
* a screen that is sent as plain text keeps the value exactly as typed, so an
  escaping bug would show the customer ``&lt;`` instead of ``<``.
"""

from __future__ import annotations

import asyncio

from mpp.admin import AdminBot

ADMIN = 1
CUSTOMER = 2


def _bot(app):
    """Capture the text together with the parse mode each send/edit used."""
    bot = AdminBot("token", [ADMIN], app)
    bot.sent = []
    bot.edits = []

    async def fake_send(chat_id, text, reply_markup=None, parse_mode=None):
        bot.sent.append((text, parse_mode, reply_markup))
        return len(bot.sent)

    async def fake_edit(chat_id, message_id, text, reply_markup=None, parse_mode=None):
        bot.edits.append((text, parse_mode, reply_markup))
        return True

    async def fake_answer(callback_id, text, **kwargs):
        return None

    async def fake_delete(chat_id, message_id):
        return None

    bot.send = fake_send  # type: ignore[method-assign]
    bot.edit_message = fake_edit  # type: ignore[method-assign]
    bot._answer = fake_answer  # type: ignore[method-assign]
    bot.delete_message = fake_delete  # type: ignore[method-assign]
    return bot


def _callback(bot, user_id, data, message_id=77):
    asyncio.run(
        bot.handle_update(
            {
                "callback_query": {
                    "id": "cb",
                    "from": {"id": user_id},
                    "message": {"message_id": message_id, "chat": {"id": user_id}},
                    "data": data,
                }
            }
        )
    )


def _customer(app, user_id=CUSTOMER):
    from mpp.database.models import Customer

    customer = app.customers.create_customer(
        "cust-esc", display_name="مشتری <تست> & دوست", initial_credits=0,
        plan_code="basic",
    )
    app.onboarding.set_telegram_user_id(int(customer["id"]), str(user_id))
    with app.db.session() as session:
        session.get(Customer, int(customer["id"])).onboarding_required = False
        session.commit()
    return customer


def test_payment_screen_escapes_plan_name_and_card_owner(app):
    _customer(app)
    app.payments.save_settings(
        card_number="6037-9912-3456-7890",
        card_owner="شرکت <ملی> & شریک",
        instructions="واریز کنید <بدون> & کارمزد",
        actor="test",
    )
    app.plans.save(
        "basic", name="بستهٔ <b>ویژه</b> & همکاران", actor="test",
    )
    bot = _bot(app)

    _callback(bot, CUSTOMER, "cust:plan:pay:basic")

    text, mode, _markup = bot.edits[-1]
    assert mode == "HTML"
    # Escaped: the tags from the data are entities, the rest of the screen is
    # intact, and a real <code> block from the panel itself still works.
    assert "&lt;b&gt;ویژه&lt;/b&gt;" in text
    assert "&amp; همکاران" in text
    assert "&lt;ملی&gt; &amp; شریک" in text
    assert "<code>" in text and "</code>" in text
    assert "<b>ویژه" not in text


def test_plain_screens_keep_the_customer_name_verbatim(app):
    """The receipt queue is plain text: escaping it would show raw entities."""
    customer = _customer(app)
    app.payments.create_receipt(
        int(customer["id"]),
        "basic",
        4_000_000,
        file_id="file-1",
        full_name="<مشتری> & دوست",
        telegram_user_id=str(CUSTOMER),
        actor="test",
    )
    bot = _bot(app)

    _callback(bot, ADMIN, "adm:payq")

    text, mode, _markup = bot.edits[-1]
    assert mode is None
    assert "<مشتری> & دوست" in text


def test_owner_welcome_html_is_passed_through_untouched(app):
    """The greeting is the owner's own HTML: escaping it would show tags."""
    bot, = (_bot(app),)
    delivered = []

    async def fake_send(chat_id, text, reply_markup=None, parse_mode=None):
        delivered.append((text, parse_mode))
        return 1

    bot.send = fake_send  # type: ignore[method-assign]
    greeting = "💎 <b>خوش آمدید</b>\n<a href='https://t.me/x'>راهنما</a>"
    asyncio.run(bot.send_welcome(chat_id=9, text=greeting))

    assert delivered, "the greeting must reach the chat when there is no banner"
    text, mode = delivered[0]
    assert mode == "HTML"
    assert text == greeting
