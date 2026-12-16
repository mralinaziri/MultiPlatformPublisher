"""Acceptance tests for the redesigned personal brand bot of Ali Naziri.

These are the owner's seven scenarios, written against the real handlers (the
hub UI, the AdminBot router and the database). The Bot API is replaced by a
recorder, exactly as in ``test_hub.py``: nothing here opens a network socket.
"""

from __future__ import annotations

import asyncio
import json

ADMIN_ID = 1
CUSTOMER_ID = 2
OTHER_ID = 3

MENU_LABELS: tuple[str, ...] = (
    "💼 ثبت سفارش پروژه",
    "👤 رزومه من",
    "🏷 تخفیفان",
    "✈️ سامانه فورواردر",
    "💬 ارتباط با من",
    "🐙 GitHub من",
)

FORWARDER_AD_WORDS = ("پلن‌های اشتراک", "سهمیهٔ روز", "ورود به پنل فورواردر")


class Recorder:
    """A fake Bot API surface: records what would be sent, never opens a wire."""

    def __init__(self) -> None:
        self.sent: list[tuple[object, str]] = []
        self.markups: list[dict | None] = []

    async def send(self, chat_id, text, reply_markup=None, parse_mode=None):
        self.sent.append((chat_id, text))
        self.markups.append(reply_markup)
        return len(self.sent)

    async def edit_message(self, chat_id, message_id, text, reply_markup=None,
                           parse_mode=None):
        await self.send(chat_id, text, reply_markup=reply_markup)
        return True

    async def send_photo(self, chat_id, photo, caption="", reply_markup=None):
        self.sent.append((chat_id, caption))
        self.markups.append(reply_markup)
        return len(self.sent)

    async def send_document(self, chat_id, document, caption=""):
        self.sent.append((chat_id, caption or f"document:{document}"))
        return len(self.sent)

    @property
    def texts(self) -> list[str]:
        return [text for _chat, text in self.sent]

    def to(self, chat_id) -> list[str]:
        return [text for chat, text in self.sent if str(chat) == str(chat_id)]

    def markup(self, chat_id, index: int = -1) -> dict | None:
        rows = [
            markups
            for (chat, _text), markups in zip(self.sent, self.markups)
            if str(chat) == str(chat_id)
        ]
        return rows[index] if rows else None

    def markup_text(self, chat_id, index: int = -1) -> str:
        return json.dumps(self.markup(chat_id, index), ensure_ascii=False)


def _bot(app, recorder: Recorder | None = None):
    from mpp.admin import AdminBot

    bot = AdminBot("123456:AAbbCCddEEffGGHHiiJJkk", [ADMIN_ID], app)
    recorder = recorder or Recorder()
    bot.send = recorder.send  # type: ignore[method-assign]
    bot.edit_message = recorder.edit_message  # type: ignore[method-assign]
    bot.send_photo = recorder.send_photo  # type: ignore[method-assign]
    bot.send_document = recorder.send_document  # type: ignore[method-assign]
    bot._call = lambda method, payload: {"ok": True, "result": {"message_id": 1}}  # type: ignore[method-assign]
    bot.membership.check = lambda *a, **k: True  # type: ignore[method-assign]
    return bot, recorder


def _callback(data: str, user_id: int, chat_id: int | None = None) -> dict:
    return {
        "id": f"cb-{data}",
        "data": data,
        "from": {"id": user_id, "username": f"user{user_id}", "first_name": "تست"},
        "message": {"chat": {"id": chat_id or user_id}, "message_id": 10},
    }


def _message(text: str, user_id: int) -> dict:
    return {
        "chat": {"id": user_id},
        "from": {"id": user_id, "username": f"user{user_id}", "first_name": "تست"},
        "text": text,
        "message_id": 11,
    }


# ------------------------------------------------------- 1) first /start


def test_new_user_start_lands_on_the_brand_identity_only(app):
    bot, recorder = _bot(app)
    asyncio.run(bot.handle_update({"message": _message("/start", CUSTOMER_ID)}))

    # One greeting, not two: the welcome and the menu are the same message.
    assert len(recorder.to(CUSTOMER_ID)) == 1
    text = recorder.to(CUSTOMER_ID)[0]
    assert "سلام! 👋" in text
    assert "خوشحالم که اینجایی" in text
    # The six sections appear once, in the order of the owner's card.
    markup = recorder.markup_text(CUSTOMER_ID)
    positions = [markup.index(label) for label in MENU_LABELS]
    assert positions == sorted(positions)
    # Nothing about the forwarder is offered or advertised at /start.
    for word in FORWARDER_AD_WORDS:
        assert word not in text, word
    assert "پنل فورواردر" not in text
    # Reading the caller never creates a forwarder customer.
    assert app.payments.find_customer(CUSTOMER_ID) is None


def test_exam_helper_sits_on_the_fourth_row_and_opens_the_stored_link(app):
    """Row four is «امتحان یار»: one full-width door to an outside system."""
    bot, recorder = _bot(app)
    asyncio.run(bot.handle_update({"message": _message("/start", CUSTOMER_ID)}))

    keyboard = recorder.markup(CUSTOMER_ID)["inline_keyboard"]
    assert len(keyboard) == 5
    assert [button["text"] for button in keyboard[3]] == ["📝 امتحان یار"]
    # The add-bots door sits right under it and opens the cooperation module.
    assert [button["text"] for button in keyboard[4]] == ["🤖 افزودن ربات‌ها به گروه"]
    assert keyboard[4][0]["callback_data"] == "co:menu"

    # Without an address it explains itself instead of showing a dead button.
    asyncio.run(bot.hub.handle_callback(_callback("hub:exam", CUSTOMER_ID)))
    assert "لینک امتحان یار هنوز تنظیم نشده است" in recorder.texts[-1]
    assert "\"url\"" not in recorder.markup_text(CUSTOMER_ID)

    # A bare @username is enough: the owner need not paste a full URL.
    app.hub.set_content("exam_url", "@emtehanyar_bot", actor="owner:1")
    asyncio.run(bot.hub.handle_callback(_callback("hub:exam", CUSTOMER_ID)))
    assert "https://t.me/emtehanyar_bot" in recorder.markup_text(CUSTOMER_ID)


def test_exam_url_is_checked_before_it_is_saved(app):
    """A dead address is refused at the admin door; a real one is stored."""
    import pytest

    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:adm:c:exam_url", ADMIN_ID)))
    for bad in ("https://", "ftp://example.com", "سلام"):
        asyncio.run(bot.hub.handle_text(ADMIN_ID, ADMIN_ID, bad))
        assert app.hub.get("exam_url") == ""
        assert "ثبت نشد:" in recorder.texts[-1]

    # A full address, t.me/name and a bare @username are all accepted.
    for good in (
        ("https://exam.example.com/start", "https://exam.example.com/start"),
        ("t.me/emtehanyar_bot", "https://t.me/emtehanyar_bot"),
        ("@emtehanyar_bot", "https://t.me/emtehanyar_bot"),
    ):
        app.hub.set_content("exam_url", good[0], actor="owner:1")
        asyncio.run(bot.hub.handle_callback(_callback("hub:exam", CUSTOMER_ID)))
        assert good[1] in recorder.markup_text(CUSTOMER_ID)
    with pytest.raises(ValueError):
        app.hub.set_content("exam_url", "not a link", actor="owner:1")


# ------------------------------------------------- 2) a second /start


def test_start_never_enters_the_funnel_even_for_a_paid_customer(app):
    """The reported bug: a paid account's /start opened step 4 of the funnel."""
    bot, recorder = _bot(app)
    funnel: list[tuple] = []

    async def fake_panel_start(chat_id, user_id, **kwargs):
        funnel.append((chat_id, user_id))
        await bot.send(chat_id, "4️⃣ مرحلهٔ آخر: تنظیم کانال مبدأ")

    bot.control_panel.start = fake_panel_start  # type: ignore[method-assign]
    # This is exactly the condition that used to redirect /start.
    bot.control_panel.has_panel = lambda _uid: True  # type: ignore[method-assign]

    asyncio.run(bot.handle_update({"message": _message("/start", CUSTOMER_ID)}))
    assert funnel == []
    assert "سلام! 👋" in recorder.texts[-1]
    assert not any("کانال مبدأ" in text for text in recorder.texts)

    # Restarting changes nothing; the funnel still never ran.
    asyncio.run(bot.handle_update({"message": _message("/start", CUSTOMER_ID)}))
    assert funnel == []

    # /panel is the explicit door into the subscription panel.
    asyncio.run(bot.handle_update({"message": _message("/panel", CUSTOMER_ID)}))
    assert funnel == [(CUSTOMER_ID, CUSTOMER_ID)]


def test_restarting_shows_the_same_menu_and_never_the_forwarder_ad(app):
    bot, recorder = _bot(app)
    asyncio.run(bot.handle_update({"message": _message("/start", CUSTOMER_ID)}))
    asyncio.run(bot.handle_update({"message": _message("/start", CUSTOMER_ID)}))

    texts = recorder.to(CUSTOMER_ID)
    assert len(texts) == 2
    for text in texts:
        assert "سلام! 👋" in text
        for word in FORWARDER_AD_WORDS:
            assert word not in text, word
    # Starting twice must not silently open the forwarder panel either.
    assert not any("cust:" in recorder.markup_text(CUSTOMER_ID, index)
                   for index in range(len(texts)))


# ---------------------------------------------------- 3) resume section


def test_resume_section_never_starts_the_forwarder(app):
    started: list[tuple] = []

    async def fake_start(chat_id, user_id, **kwargs):
        started.append((chat_id, user_id))

    bot, recorder = _bot(app)
    bot.control_panel.start = fake_start  # type: ignore[method-assign]
    asyncio.run(bot.hub.handle_callback(_callback("hub:resume", CUSTOMER_ID)))
    for screen in ("hub:r:intro", "hub:r:skills", "hub:r:tech", "hub:r:edu", "hub:r:work"):
        asyncio.run(bot.hub.handle_callback(_callback(screen, CUSTOMER_ID)))

    assert started == []
    assert "رزومهٔ من" in recorder.texts[0]
    for text in recorder.texts:
        for word in FORWARDER_AD_WORDS:
            assert word not in text, word
    # A resume visitor's own draft state is untouched.
    assert app.hub.draft(CUSTOMER_ID) is None


def test_unused_about_content_keys_are_gone_from_panel_and_code(app):
    from mpp.hub.service import CONTENT_DEFAULTS
    from mpp.hub.ui import CONTENT_LABELS

    removed = {
        "about_intro", "about_field", "about_interests",
        "about_path", "about_goals",
    }
    # No dead key is seeded or offered in the owner's content editor.
    assert not removed & set(CONTENT_DEFAULTS)
    assert not removed & set(CONTENT_LABELS)
    assert not removed & set(app.hub.content())
    # The one line the shortened résumé still reads stays editable.
    assert "about_tagline" in CONTENT_DEFAULTS
    assert "about_tagline" in CONTENT_LABELS


def test_resume_prefers_the_live_github_list_over_stored_rows(app, monkeypatch):
    from mpp.hub.ui import HubUI

    app.hub.set_content("github_username", "mralinaziri")
    app.hub.add_repository("old-repo", "https://github.com/mralinaziri/old")
    bot, recorder = _bot(app)

    async def fake_live(_self, _username):
        return [
            {"name": "new-repo", "url": "https://github.com/mralinaziri/new"},
        ]

    monkeypatch.setattr(HubUI, "_github_live", fake_live)
    asyncio.run(bot.hub.handle_callback(_callback("hub:about", CUSTOMER_ID)))
    markup = recorder.markup_text(CUSTOMER_ID)
    assert "https://github.com/mralinaziri/new" in markup
    # A repository the owner removed is no longer advertised.
    assert "https://github.com/mralinaziri/old" not in markup


def test_resume_is_one_short_screen_with_github_project_links(app):
    app.hub.set_content("github_username", "mralinaziri")
    app.hub.add_repository(
        "MultiPlatformPublisher",
        "https://github.com/mralinaziri/MultiPlatformPublisher",
    )
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:about", CUSTOMER_ID)))
    text = recorder.texts[-1]
    assert "رزومهٔ من" in text
    assert app.hub.get("resume_intro") in text
    assert app.hub.get("resume_focus") in text
    # The résumé is one short screen now, not five duplicated blocks.
    assert "مسیر کاری" not in text
    markup = recorder.markup_text(CUSTOMER_ID)
    assert "https://github.com/mralinaziri/MultiPlatformPublisher" in markup
    assert "hub:home" in markup


# ---------------------------------------------------- 4) order section


def test_order_section_runs_its_own_form_without_the_forwarder(app):
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:order", CUSTOMER_ID)))
    assert "ثبت سفارش پروژه" in recorder.texts[-1]

    asyncio.run(bot.hub.handle_callback(_callback("hub:order:new", CUSTOMER_ID)))
    draft = app.hub.draft(CUSTOMER_ID)
    assert draft is not None and draft["step"] == "order:title"

    asyncio.run(bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "سایت فروشگاهی"))
    draft = app.hub.draft(CUSTOMER_ID)
    assert draft["data"]["title"] == "سایت فروشگاهی"
    assert draft["step"] == "order:category"
    for text in recorder.texts:
        for word in FORWARDER_AD_WORDS:
            assert word not in text, word
    # The forwarder's customer record is still untouched by an order.
    assert app.payments.find_customer(CUSTOMER_ID) is None


# ------------------------------------------------ 5) the فوروارد button


def test_only_the_forwarder_button_starts_the_forwarder_flow(app):
    bot, recorder = _bot(app)

    # Every other section first: still no forwarder panel.
    for data in ("hub:home", "hub:about", "hub:resume", "hub:order",
                 "hub:takhfifan", "hub:coop", "hub:contact", "hub:github"):
        asyncio.run(bot.hub.handle_callback(_callback(data, CUSTOMER_ID)))
    assert not any("پنل فورواردر" in text for text in recorder.to(CUSTOMER_ID))

    started: list[tuple] = []

    async def fake_start(chat_id, user_id, **kwargs):
        started.append((chat_id, user_id))

    bot.control_panel.start = fake_start  # type: ignore[method-assign]
    asyncio.run(bot.hub.handle_callback(_callback("hub:fwd", CUSTOMER_ID)))
    # The section itself is only a card with the way in.
    assert "🔄 فوروارد" in recorder.texts[-1]
    assert "hub:fwd:panel" in recorder.markup_text(CUSTOMER_ID)
    assert started == []

    asyncio.run(bot.hub.handle_callback(_callback("hub:fwd:panel", CUSTOMER_ID)))
    assert started == [(CUSTOMER_ID, CUSTOMER_ID)]


# ------------------------------ 6) leaving the forwarder, no state clash


def test_leaving_the_forwarder_returns_to_the_menu_without_mixing_state(app):
    bot, recorder = _bot(app)

    # A half-filled order is open.
    asyncio.run(bot.hub.handle_callback(_callback("hub:order:new", CUSTOMER_ID)))
    asyncio.run(bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "پروژهٔ نیمه‌کاره"))
    before = app.hub.draft(CUSTOMER_ID)

    # The visitor goes into the forwarder and back to the main menu.
    asyncio.run(bot.hub.handle_callback(_callback("hub:fwd", CUSTOMER_ID)))
    asyncio.run(bot.hub.handle_callback(_callback("hub:home", CUSTOMER_ID)))
    assert "🏠 منوی اصلی" in recorder.texts[-1]

    # The forwarder never consumed or rewrote the order draft.
    after = app.hub.draft(CUSTOMER_ID)
    assert after["step"] == before["step"]
    assert after["data"] == before["data"]

    # Continuing the order still lands exactly where it stopped.
    asyncio.run(bot.hub.handle_callback(_callback("hub:order:resume", CUSTOMER_ID)))
    assert "مرحلهٔ 2 از 9" in recorder.texts[-1]

    # Cancelling drops only the order draft, and only for this person.
    asyncio.run(bot.hub.handle_callback(_callback("hub:order:cancel", CUSTOMER_ID)))
    assert app.hub.draft(CUSTOMER_ID) is None
    assert "🏠 منوی اصلی" in recorder.texts[-1]


# -------------------------------------- 7) two users at the same time


def test_two_users_in_different_sections_do_not_mix_state(app):
    bot, recorder = _bot(app)

    async def flow() -> None:
        # Customer A starts an order form...
        await bot.hub.handle_callback(_callback("hub:order:new", CUSTOMER_ID))
        await bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "پروژهٔ کاربر اول")
        # ...while customer B browses the resume and opens a cooperation form.
        await bot.hub.handle_callback(_callback("hub:resume", OTHER_ID))
        await bot.hub.handle_callback(_callback("hub:coop:new", OTHER_ID))
        await bot.hub.handle_callback(_callback("hub:coop:kind:project", OTHER_ID))
        await bot.hub.handle_text(OTHER_ID, OTHER_ID, "پیشنهاد همکاری برای تیم شما")
        await bot.hub.handle_text(OTHER_ID, OTHER_ID, "@other")
        # A's draft must still be exactly A's.
        await bot.hub.handle_callback(_callback("hub:o:cat:shop", CUSTOMER_ID))

    asyncio.run(flow())

    first = app.hub.draft(CUSTOMER_ID)
    assert first["data"]["title"] == "پروژهٔ کاربر اول"
    assert first["step"] == "order:description"
    assert app.hub.draft(OTHER_ID) is None  # B's form was submitted

    requests = app.hub.list_messages(kind="cooperation")
    assert len(requests) == 1
    assert requests[0]["telegram_user_id"] == str(OTHER_ID)
    assert "پیشنهاد همکاری" in requests[0]["body"]
    # Each person got their own acknowledgement.
    assert any("درخواست همکاری ثبت شد" in text for text in recorder.to(OTHER_ID))
    assert not any("درخواست همکاری ثبت شد" in text for text in recorder.to(CUSTOMER_ID))


# ------------------------------------------------ cooperation + inbox


def test_cooperation_request_is_stored_and_reachable_from_the_admin_panel(app):
    bot, recorder = _bot(app)

    async def flow() -> None:
        await bot.hub.handle_callback(_callback("hub:coop", CUSTOMER_ID))
        await bot.hub.handle_callback(_callback("hub:coop:new", CUSTOMER_ID))
        await bot.hub.handle_callback(_callback("hub:coop:kind:outsourcing", CUSTOMER_ID))
        await bot.hub.handle_text(
            CUSTOMER_ID, CUSTOMER_ID,
            "می‌خواهم بخش فنی محصولمان را برون‌سپاری کنم؛ تیم کوچکی داریم.",
        )
        await bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "@customer")

    asyncio.run(flow())
    stored = app.hub.list_messages(kind="cooperation")[0]
    assert stored["subject"] == "برون‌سپاری بخشی از کار"
    assert stored["contact_value"] == "@customer"
    assert stored["status"] == "new"
    # The owner was told, with a button that opens the stored request.
    assert any("درخواست همکاری تازه" in text for text in recorder.to(ADMIN_ID))
    assert f"hub:adm:mv:{stored['id']}" in recorder.markup_text(ADMIN_ID)

    # The admin panel lists it and can answer it in the customer's chat.
    asyncio.run(bot.hub.handle_callback(_callback("hub:adm:ms", ADMIN_ID)))
    assert "پیام‌های دریافتی" in recorder.texts[-1]
    assert "برون‌سپاری" in recorder.texts[-1]

    asyncio.run(bot.hub.handle_callback(_callback(f"hub:adm:mw:{stored['id']}", ADMIN_ID)))
    asyncio.run(bot.hub.handle_text(ADMIN_ID, ADMIN_ID, "ممنون، پیشنهادت را بررسی می‌کنم"))
    assert any("بررسی می‌کنم" in text for text in recorder.to(CUSTOMER_ID))
    assert app.hub.message(stored["id"])["status"] == "replied"


def test_a_short_cooperation_proposal_is_refused(app):
    bot, recorder = _bot(app)

    async def flow() -> None:
        await bot.hub.handle_callback(_callback("hub:coop:new", CUSTOMER_ID))
        await bot.hub.handle_callback(_callback("hub:coop:kind:project", CUSTOMER_ID))
        await bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "سلام")

    asyncio.run(flow())
    assert any("کوتاه است" in text for text in recorder.to(CUSTOMER_ID))
    assert app.hub.list_messages() == []
    assert app.hub.draft(CUSTOMER_ID)["step"] == "coop:body"


# ------------------------------------------------------- admin gate


def test_a_customer_cannot_reach_the_inbox_or_the_stats(app):
    bot, recorder = _bot(app)
    for data in ("hub:adm", "hub:adm:ms", "hub:adm:st"):
        asyncio.run(bot.hub.handle_callback(_callback(data, CUSTOMER_ID)))
    assert not any("پیام‌های دریافتی" in text for text in recorder.to(CUSTOMER_ID))
    assert not any("آمار کاربران" in text for text in recorder.to(CUSTOMER_ID))
    assert app.hub.draft(CUSTOMER_ID) is None


# ------------------------------------------------------- usage stats


def test_each_section_bumps_its_usage_counter(app):
    bot, _recorder = _bot(app)
    for data in ("hub:about", "hub:about", "hub:resume", "hub:fwd", "hub:coop"):
        asyncio.run(bot.hub.handle_callback(_callback(data, CUSTOMER_ID)))

    usage = {row["section"]: row["hits"] for row in app.hub.usage()}
    assert usage["about"] == 2
    assert usage["resume"] == 1
    assert usage["forwarder"] == 1
    assert usage["cooperation"] == 1
    assert app.hub.stats()["usage_total"] == 5

    bot2, recorder2 = _bot(app)
    asyncio.run(bot2.hub.handle_callback(_callback("hub:adm:st", ADMIN_ID)))
    report = recorder2.texts[-1]
    assert "آمار کاربران و استفاده" in report
    assert "رزومهٔ من: 2 بازدید" in report


def test_takhfifan_is_the_watcher_feed_not_a_product_card(app):
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:takhfifan", CUSTOMER_ID)))
    text = recorder.texts[-1]
    assert "تخفیفان" in text and "دیجی‌کالا" in text
    assert "روشن کردن اعلان تخفیف‌ها" in recorder.markup_text(CUSTOMER_ID)
    # The old product introduction is never shown here.
    assert "معرفی محصول" not in text

    app.hub.update_product("takhfifan", demo_url="https://example.com/takhfifan")
    asyncio.run(bot.hub.handle_callback(_callback("hub:takhfifan", CUSTOMER_ID)))
    assert "https://example.com/takhfifan" in recorder.markup_text(CUSTOMER_ID)


def test_github_screen_links_the_profile_and_the_star_invite(app):
    app.hub.set_content("github_username", "example")
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:github", CUSTOMER_ID)))
    markup = recorder.markup_text(CUSTOMER_ID)
    assert "https://github.com/example" in markup
    assert "?tab=repositories" in markup
    assert "ستاره" in recorder.texts[-1]


def test_takhfifan_switch_is_separate_from_the_general_notifications(app):
    bot, _recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:tkf:notify", CUSTOMER_ID)))
    user = app.hub.user(CUSTOMER_ID)
    assert user["takhfifan_notifications"] is True
    assert user["notifications"] is True

    asyncio.run(bot.hub.handle_callback(_callback("hub:tkf:notify", CUSTOMER_ID)))
    user = app.hub.user(CUSTOMER_ID)
    assert user["takhfifan_notifications"] is False
    # The general switch was never touched by the discount switch.
    assert user["notifications"] is True


_SAMPLE_FEED = {
    "items": [
        {
            "id": "dkp-1",
            "title": "کالای تست",
            "price": "1,200,000 تومان",
            "old_price": "1,500,000",
            "discount": "20%",
            "url": "https://www.digikala.com/product/dkp-1/",
        }
    ]
}


def test_watcher_feed_is_stored_once_and_sent_only_to_discount_subscribers(app):
    from mpp.hub.takhfifan import format_discount, parse_feed

    items = parse_feed(_SAMPLE_FEED)
    assert len(items) == 1
    assert items[0]["price"] == 1_200_000
    assert items[0]["old_price"] == 1_500_000
    assert items[0]["discount_percent"] == 20
    assert "تخفیف تازه" in format_discount(items[0])

    bot, recorder = _bot(app)
    new = app.hub.save_discounts(items)
    assert len(new) == 1
    # Polling the same feed again changes nothing and sends nothing.
    assert app.hub.save_discounts(items) == []
    # Nobody has turned the discount switch on yet.
    assert asyncio.run(bot.hub.notify_discounts(new)) == 0
    assert not any("تخفیف تازه" in text for text in recorder.texts)

    asyncio.run(bot.hub.handle_callback(_callback("hub:tkf:notify", CUSTOMER_ID)))
    assert asyncio.run(bot.hub.notify_discounts(new)) == 1
    assert "تخفیف تازه" in recorder.to(CUSTOMER_ID)[-1]
    # Opting out of the general hub notices does not silence discounts.
    app.hub.set_notifications(CUSTOMER_ID, False)
    assert asyncio.run(bot.hub.notify_discounts(new)) == 1


# -------------------------------------------- 8) the exam helper (row four)


def test_exam_buy_shows_the_four_amounts_and_the_owner_card(app):
    """«خرید اشتراک»: four top-up amounts, then one card and a receipt wait."""
    app.payments.save_settings(card_number="6104337380460277", card_owner="علی نظیری")
    bot, recorder = _bot(app)

    asyncio.run(bot.hub.handle_callback(_callback("hub:exam:buy", CUSTOMER_ID)))
    markup = recorder.markup_text(CUSTOMER_ID)
    # Every step shows the rial price and its toman equivalent, so a customer
    # never has to convert the amount in their head.
    for amount, toman in (
        ("2,500,000", "250,000"),
        ("5,000,000", "500,000"),
        ("7,500,000", "750,000"),
        ("10,000,000", "1,000,000"),
    ):
        assert amount in markup, amount
        assert toman in markup, toman
    assert "ریال" in markup and "تومان" in markup

    asyncio.run(bot.hub.handle_callback(_callback("hub:exam:amt:5000000", CUSTOMER_ID)))
    text = recorder.texts[-1]
    assert "5,000,000 ریال" in text and "500,000 تومان" in text
    # The card is one tap-to-copy code entity in the plain digits, so an RTL
    # client cannot reverse its groups and a tap copies it exactly.
    assert "<code>6104337380460277</code>" in text
    assert "علی نظیری" in text
    copy_buttons = [
        button
        for row in recorder.markup(CUSTOMER_ID)["inline_keyboard"]
        for button in row
        if button.get("copy_text")
    ]
    assert copy_buttons
    assert copy_buttons[0]["copy_text"] == {"text": "6104337380460277"}
    # The next picture from this chat is the receipt of that amount.
    draft = app.hub.draft(CUSTOMER_ID)
    assert draft["step"] == "exam:receipt"
    assert draft["data"]["amount"] == 5_000_000


def test_exam_apk_asks_for_name_family_and_grade_then_tells_the_owner(app):
    bot, recorder = _bot(app)

    asyncio.run(bot.hub.handle_callback(_callback("hub:exam:apk", CUSTOMER_ID)))
    assert "نام کوچک" in recorder.texts[-1]

    asyncio.run(bot.handle_update({"message": _message("رضا", CUSTOMER_ID)}))
    assert "نام خانوادگی" in recorder.texts[-1]

    asyncio.run(bot.handle_update({"message": _message("محمدی", CUSTOMER_ID)}))
    assert "مقطع تحصیلی" in recorder.texts[-1]

    asyncio.run(bot.handle_update({"message": _message("دوازدهم", CUSTOMER_ID)}))
    owner_text = "\n".join(recorder.to(ADMIN_ID))
    assert "نام: رضا" in owner_text
    assert "نام خانوادگی: محمدی" in owner_text
    assert "دوازدهم" in owner_text
    assert "APK" in owner_text
    assert app.hub.draft(CUSTOMER_ID) is None
    assert "منتظر" in recorder.to(CUSTOMER_ID)[-1] or "فرستاده" in recorder.to(CUSTOMER_ID)[-1]


def test_exam_receipt_photo_reaches_the_owner(app):
    app.payments.save_settings(card_number="6104337380460277", card_owner="علی نظیری")
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:exam:amt:2500000", CUSTOMER_ID)))

    photo = {
        "message": {
            "chat": {"id": CUSTOMER_ID},
            "from": {"id": CUSTOMER_ID, "first_name": "تست", "username": "user2"},
            "message_id": 12,
            "photo": [{"file_id": "file-1", "file_unique_id": "uniq-1"}],
        }
    }
    asyncio.run(bot.handle_update(photo))
    captions = [text for chat, text in recorder.sent if chat == ADMIN_ID]
    assert any("رسید شارژ امتحان یار" in text and "2,500,000" in text for text in captions)
    assert app.hub.draft(CUSTOMER_ID) is None
    assert "رسید دریافت شد" in recorder.to(CUSTOMER_ID)[-1]
