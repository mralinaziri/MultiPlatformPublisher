from __future__ import annotations

import asyncio
import json

from sqlalchemy import inspect, text

from mpp.admin import AdminBot
from mpp.database import migrations
from mpp.hub.service import HubService

ADMIN_ID = 1
CUSTOMER_ID = 2


class Recorder:
    """A fake Bot API surface: records what would be sent, never opens a wire."""

    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []
        self.markups: list[dict | None] = []

    async def send(self, chat_id, text, reply_markup=None, parse_mode=None):
        self.sent.append((int(chat_id) if str(chat_id).lstrip("-").isdigit() else chat_id, text))
        self.markups.append(reply_markup)
        return len(self.sent)

    async def edit_message(self, chat_id, message_id, text, reply_markup=None,
                           parse_mode=None):
        await self.send(chat_id, text, reply_markup=reply_markup)
        return True

    async def send_photo(self, chat_id, photo, caption="", reply_markup=None):
        self.sent.append((int(chat_id), caption))
        self.markups.append(reply_markup)
        return len(self.sent)

    async def send_document(self, chat_id, document, caption=""):
        self.sent.append((int(chat_id), caption or f"document:{document}"))
        return len(self.sent)

    @property
    def texts(self) -> list[str]:
        return [text for _chat, text in self.sent]

    def to(self, chat_id: int) -> list[str]:
        return [text for chat, text in self.sent if str(chat) == str(chat_id)]

    def all_markup_text(self) -> str:
        return json.dumps(self.markups, ensure_ascii=False)


def _bot(app, recorder: Recorder | None = None) -> tuple[AdminBot, Recorder]:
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
        "from": {"id": user_id, "username": "tester", "first_name": "تست"},
        "message": {"chat": {"id": chat_id or user_id}, "message_id": 10},
    }


def _message(text: str, user_id: int) -> dict:
    return {
        "chat": {"id": user_id},
        "from": {"id": user_id, "username": "tester", "first_name": "تست"},
        "text": text,
        "message_id": 11,
    }


def _run_order_wizard(bot: AdminBot) -> None:
    """Drive the whole nine-step form through the hub itself."""

    async def flow() -> None:
        await bot.hub.handle_callback(_callback("hub:order:new", CUSTOMER_ID))
        await bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "سایت فروشگاهی با پنل")
        await bot.hub.handle_callback(_callback("hub:o:cat:shop", CUSTOMER_ID))
        await bot.hub.handle_text(
            CUSTOMER_ID, CUSTOMER_ID, "یک فروشگاه اینترنتی با درگاه و پنل مدیریت می‌خواهم"
        )
        await bot.hub.handle_callback(_callback("hub:o:bt:fixed", CUSTOMER_ID))
        await bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "20,000,000")
        await bot.hub.handle_callback(_callback("hub:o:cur:IRR", CUSTOMER_ID))
        await bot.hub.handle_callback(_callback("hub:o:skip-deadline", CUSTOMER_ID))
        await bot.hub.handle_callback(_callback("hub:o:urg:normal", CUSTOMER_ID))
        await bot.hub.handle_callback(_callback("hub:o:skip-attach", CUSTOMER_ID))
        await bot.hub.handle_callback(_callback("hub:o:cp:telegram", CUSTOMER_ID))
        await bot.hub.handle_callback(_callback("hub:o:submit", CUSTOMER_ID))

    asyncio.run(flow())


# ------------------------------------------------------------------ defaults


def test_hub_defaults_seed_the_requested_welcome_and_products(app):
    service: HubService = app.hub
    content = service.content()
    assert "خوشحالم که اینجایی" in content["welcome_text"]
    codes = {row["code"] for row in service.list_products(active_only=False)}
    assert {"forwarder", "takhfifan"} <= codes
    # No fabricated skill is ever seeded: the owner declares their own.
    assert service.list_skills() == []
    assert service.list_technologies() == []
    assert service.list_portfolio() == []


def test_content_is_editable(app):
    app.hub.set_content("brand_name", "برند تست", actor="owner:1")
    assert app.hub.get("brand_name") == "برند تست"
    try:
        app.hub.set_content("unknown_key", "x")
    except ValueError:
        pass
    else:  # pragma: no cover - a regression must fail loudly
        raise AssertionError("an unknown content key must be refused")


# ------------------------------------------------------------------- routing


def test_start_shows_the_six_sections_of_the_owner_card(app):
    bot, recorder = _bot(app)
    asyncio.run(bot.handle_update({"message": _message("/start", CUSTOMER_ID)}))
    menu = recorder.all_markup_text()
    labels = (
        "ثبت سفارش پروژه", "رزومه من", "تخفیفان",
        "سامانه فورواردر", "ارتباط با من", "GitHub من",
    )
    positions = [menu.index(label) for label in labels]
    assert positions == sorted(positions)
    # The card's layout exactly: three rows of two buttons, then the exam
    # helper alone across the fourth row, then the volunteer door.
    keyboard = recorder.markups[-1]["inline_keyboard"]
    assert len(keyboard) == 5
    assert all(len(row) == 2 for row in keyboard[:3])
    assert [row["text"] for row in keyboard[3]] == ["📝 امتحان یار"]
    assert [row["text"] for row in keyboard[4]] == ["🤖 افزودن ربات‌ها به گروه"]
    assert keyboard[4][0]["callback_data"] == "co:menu"
    # Cooperation left the main menu for the forwarder, the bell is gone, and
    # the admin entry is never offered to a customer.
    assert "همکاری با ما" not in menu
    assert "اعلان" not in menu
    assert "پنل مدیریت" not in menu

    asyncio.run(bot.hub.handle_callback(_callback("hub:fwd", CUSTOMER_ID)))
    assert "hub:coop" not in json.dumps(recorder.markups[-1], ensure_ascii=False)


def test_admin_entry_is_not_reachable_by_a_customer(app):
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:adm", CUSTOMER_ID)))
    assert "مدیریت مرکز برند" not in "\n".join(recorder.texts)
    assert "منوی اصلی" in recorder.texts[-1]


def test_forwarder_section_opens_the_existing_customer_panel(app):
    bot, _recorder = _bot(app)
    started: list[tuple] = []

    async def fake_start(chat_id, user_id, **kwargs):
        started.append((chat_id, user_id))

    bot.control_panel.start = fake_start  # type: ignore[method-assign]
    asyncio.run(bot.hub.handle_callback(_callback("hub:fwd:panel", CUSTOMER_ID)))
    assert started == [(CUSTOMER_ID, CUSTOMER_ID)]


def test_start_of_an_existing_customer_still_opens_the_brand_menu(app):
    app.payments.ensure_customer(
        CUSTOMER_ID, username="tester", full_name="مشتری قدیمی",
        phone_number="09120000000",
    )
    bot, recorder = _bot(app)
    asyncio.run(bot.handle_update({"message": _message("/start", CUSTOMER_ID)}))
    # /start is the brand menu for everyone; the panel is never a redirect
    # away from it (that redirect is what ran the funnel on a paid account).
    assert "سلام! 👋" in recorder.texts[-1]
    assert "cust:" not in json.dumps(recorder.markups[-1], ensure_ascii=False)

    # /panel is the explicit way back into the subscription screens.
    asyncio.run(bot.handle_update({"message": _message("/panel", CUSTOMER_ID)}))
    assert "cust:" in json.dumps(recorder.markups[-1], ensure_ascii=False)

    # And the finished panel offers the way back to the brand hub.
    bot.control_panel._funnel_state = lambda _customer: {  # type: ignore[method-assign]
        "channel_ok": True, "bots_ok": True, "paid": True, "source_ok": True,
    }
    asyncio.run(bot.control_panel.customer_home(CUSTOMER_ID, CUSTOMER_ID))
    assert "hub:home" in json.dumps(recorder.markups[-1], ensure_ascii=False)


def test_start_shows_the_hub_to_a_newcomer_without_registering_them(app):
    bot, recorder = _bot(app)
    asyncio.run(bot.handle_update({"message": _message("/start", CUSTOMER_ID)}))
    assert "سلام! 👋" in recorder.texts[-1]
    # Reading who is calling must not create a pending customer row.
    assert app.payments.find_customer(CUSTOMER_ID) is None


def test_forwarder_screen_reads_the_subscription_without_creating_a_customer(app):
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:fwd", CUSTOMER_ID)))
    assert "هنوز ثبت‌نام نکرده‌ای" in recorder.texts[-1]
    assert app.payments.find_customer(CUSTOMER_ID) is None


def test_order_list_button_opens_the_order_detail(app):
    order = app.hub.create_order(
        CUSTOMER_ID, CUSTOMER_ID, {"title": "پروژهٔ منو", "category": "website"}
    )
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback(f"hub:o:{order['code']}", CUSTOMER_ID)))
    assert order["code"] in recorder.texts[-1]
    assert "ثبت سفارش پروژه" not in recorder.texts[-1]


# --------------------------------------------------------------- order flow


def test_order_wizard_persists_and_notifies(app):
    bot, recorder = _bot(app)
    _run_order_wizard(bot)

    orders = app.hub.list_orders(telegram_user_id=CUSTOMER_ID)
    assert len(orders) == 1
    order = orders[0]
    assert order["code"] == "HB-00001"
    assert order["status"] == "submitted"
    assert order["category"] == "shop"
    assert order["budget_min"] == 20_000_000
    assert order["title"] == "سایت فروشگاهی با پنل"
    # The draft is gone, so the next plain message is not eaten by the form.
    assert app.hub.draft(CUSTOMER_ID) is None
    # The customer gets the receipt, the owner gets the working card.
    assert any("HB-00001" in text for text in recorder.to(CUSTOMER_ID))
    owner_texts = recorder.to(ADMIN_ID)
    assert any("سفارش جدید" in text and "HB-00001" in text for text in owner_texts)
    assert all("توکن" not in text for text in recorder.texts)


def test_wizard_rejects_an_invalid_budget(app):
    bot, recorder = _bot(app)

    async def flow() -> None:
        await bot.hub.handle_callback(_callback("hub:order:new", CUSTOMER_ID))
        await bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "پروژه تست")
        await bot.hub.handle_callback(_callback("hub:o:cat:website", CUSTOMER_ID))
        await bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "توضیح کافی برای این پروژه")
        await bot.hub.handle_callback(_callback("hub:o:bt:fixed", CUSTOMER_ID))
        await bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "خیلی زیاد")

    asyncio.run(flow())
    assert any("مبلغ معتبر نیست" in text for text in recorder.to(CUSTOMER_ID))
    assert app.hub.list_orders(telegram_user_id=CUSTOMER_ID) == []


def test_document_attachment_is_accepted_and_keeps_its_name(app):
    bot, _recorder = _bot(app)

    async def flow() -> None:
        await bot.hub.handle_callback(_callback("hub:order:new", CUSTOMER_ID))
        await bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "پروژه با پیوست")
        await bot.hub.handle_callback(_callback("hub:o:cat:custom", CUSTOMER_ID))
        await bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "نیازمندی کامل این پروژه")
        await bot.hub.handle_callback(_callback("hub:o:bt:negotiable", CUSTOMER_ID))
        await bot.hub.handle_callback(_callback("hub:o:skip-deadline", CUSTOMER_ID))
        await bot.hub.handle_callback(_callback("hub:o:urg:normal", CUSTOMER_ID))
        await bot.hub.handle_photo(CUSTOMER_ID, CUSTOMER_ID, {
            "document": {
                "file_id": "DOC-1", "file_unique_id": "U1",
                "file_name": "brief.pdf", "mime_type": "application/pdf",
            }
        })
        await bot.hub.handle_callback(_callback("hub:o:cp:telegram", CUSTOMER_ID))
        await bot.hub.handle_callback(_callback("hub:o:submit", CUSTOMER_ID))

    asyncio.run(flow())
    order = app.hub.list_orders(telegram_user_id=CUSTOMER_ID)[0]
    assert order["attachments"][0]["name"] == "brief.pdf"
    assert order["attachments"][0]["file_id"] == "DOC-1"


def test_admin_can_send_a_file_to_the_customer(app):
    order = app.hub.create_order(
        CUSTOMER_ID, CUSTOMER_ID, {"title": "پروژه فایل", "category": "other"}
    )
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback(f"hub:adm:of:{order['id']}", ADMIN_ID)))
    asyncio.run(
        bot.hub.handle_photo(ADMIN_ID, ADMIN_ID, {
            "document": {"file_id": "OUT-1", "file_unique_id": "U2",
                         "file_name": "quote.pdf", "mime_type": "application/pdf"}
        })
    )
    assert any("HB-00001" in text for _chat, text in recorder.sent)
    assert any("quote.pdf" in event["text"] for event in app.hub.order_events(order["id"]))


def test_a_stale_draft_does_not_swallow_a_later_message(app):
    from datetime import timedelta

    from mpp.database.clock import utcnow

    app.hub.save_draft(CUSTOMER_ID, "order:title", {"title": "نیمه‌کاره"})
    with app.db.session() as session:
        session.execute(
            text("UPDATE hub_drafts SET updated_at = :stamp"),
            {"stamp": utcnow() - timedelta(days=3)},
        )
        session.commit()
    bot, _recorder = _bot(app)
    handled = asyncio.run(bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "سلام"))
    assert handled is False
    assert app.hub.draft(CUSTOMER_ID) is None


def test_a_customer_only_sees_their_own_order(app):
    first = app.hub.create_order(
        CUSTOMER_ID, CUSTOMER_ID, {"title": "پروژه من", "category": "website"}
    )
    app.hub.create_order(99, 99, {"title": "پروژه دیگری", "category": "website"})
    bot, recorder = _bot(app)

    asyncio.run(bot.hub.show_customer_order(CUSTOMER_ID, CUSTOMER_ID, first["code"]))
    assert "HB-00001" in recorder.texts[-1]

    # A different Telegram id asking for the same code must not see it.
    asyncio.run(bot.hub.show_customer_order(99, 99, first["code"]))
    assert "پیدا نشد" in recorder.texts[-1]


# -------------------------------------------------------------- admin actions


def test_admin_quote_moves_the_status_and_messages_the_customer(app):
    order = app.hub.create_order(
        CUSTOMER_ID, CUSTOMER_ID, {"title": "پروژه قیمت", "category": "webapp"}
    )
    bot, recorder = _bot(app)

    asyncio.run(bot.hub.handle_callback(_callback(f"hub:adm:oq:{order['id']}", ADMIN_ID)))
    asyncio.run(bot.hub.handle_text(ADMIN_ID, ADMIN_ID, "15,000,000 | 21"))

    updated = app.hub.get_order(order["id"])
    assert updated is not None
    assert updated["status"] == "quoted"
    assert updated["quote_amount"] == 15_000_000
    assert updated["quote_days"] == 21
    assert any("پیشنهاد قیمت" in text for text in recorder.to(CUSTOMER_ID))


def test_customer_accepts_their_own_quote(app):
    order = app.hub.create_order(
        CUSTOMER_ID, CUSTOMER_ID, {"title": "پروژه پذیرش", "category": "api"}
    )
    app.hub.set_quote(order["id"], 9_000_000, days=10)
    bot, recorder = _bot(app)
    asyncio.run(
        bot.hub.handle_callback(
            _callback(f"hub:o:accept:{order['code']}", CUSTOMER_ID)
        )
    )
    assert app.hub.get_order(order["id"])["status"] == "accepted"
    assert any("تأیید کرد" in text for text in recorder.to(ADMIN_ID))


def test_another_user_cannot_accept_someone_elses_quote(app):
    order = app.hub.create_order(
        CUSTOMER_ID, CUSTOMER_ID, {"title": "پروژه محافظت", "category": "api"}
    )
    app.hub.set_quote(order["id"], 9_000_000)
    bot, _recorder = _bot(app)
    asyncio.run(
        bot.hub.handle_callback(_callback(f"hub:o:accept:{order['code']}", 99))
    )
    assert app.hub.get_order(order["id"])["status"] == "quoted"


def test_admin_sees_the_hub_users(app):
    app.hub.touch_user(CUSTOMER_ID, username="ali", full_name="علی")
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:adm:us", ADMIN_ID)))
    assert "کاربران ربات" in recorder.texts[-1]
    assert "@ali" in recorder.texts[-1]


def test_status_change_is_notified_and_logged(app):
    order = app.hub.create_order(
        CUSTOMER_ID, CUSTOMER_ID, {"title": "پروژه وضعیت", "category": "bot"}
    )
    bot, recorder = _bot(app)
    asyncio.run(
        bot.hub.handle_callback(_callback(f"hub:adm:os:{order['id']}:in_progress", ADMIN_ID))
    )
    updated = app.hub.get_order(order["id"])
    assert updated["status"] == "in_progress"
    assert any("در حال اجرا" in text for text in recorder.to(CUSTOMER_ID))
    events = app.hub.order_events(order["id"])
    assert any("در حال اجرا" in event["text"] for event in events)


def test_broadcast_skips_people_who_turned_notifications_off(app):
    app.hub.touch_user(CUSTOMER_ID, username="first")
    app.hub.touch_user(77, username="second")
    app.hub.set_notifications(77, False)
    bot, recorder = _bot(app)

    asyncio.run(bot.hub.handle_callback(_callback("hub:adm:bc", ADMIN_ID)))
    asyncio.run(bot.hub.handle_text(ADMIN_ID, ADMIN_ID, "نسخهٔ جدید منتشر شد"))

    assert any("نسخهٔ جدید" in text for text in recorder.to(CUSTOMER_ID))
    assert recorder.to(77) == []
    assert any("۱ کاربر" in text or "1 کاربر" in text for text in recorder.to(ADMIN_ID))


def test_admin_can_edit_a_content_field_through_the_bot(app):
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:adm:c:resume_goals", ADMIN_ID)))
    asyncio.run(bot.hub.handle_text(ADMIN_ID, ADMIN_ID, "هدف تازهٔ من"))
    assert app.hub.get("resume_goals") == "هدف تازهٔ من"
    assert any("متن‌های قابل ویرایش" in text for text in recorder.to(ADMIN_ID))


def test_admin_can_add_and_delete_a_skill(app):
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:adm:sk:cat:backend", ADMIN_ID)))
    asyncio.run(bot.hub.handle_text(ADMIN_ID, ADMIN_ID, "Python"))
    skills = app.hub.list_skills()
    assert [row["name"] for row in skills] == ["Python"]
    # Category labels are Persian everywhere, not the internal English names.
    assert skills[0]["category_label"] == "توسعهٔ بک‌اند"
    asyncio.run(bot.hub.handle_callback(_callback("hub:r:skills", CUSTOMER_ID)))
    rendered = "\n".join(recorder.to(CUSTOMER_ID))
    assert "توسعهٔ بک‌اند" in rendered
    assert "Backend Development" not in rendered
    asyncio.run(
        bot.hub.handle_callback(_callback(f"hub:adm:sk:del:{skills[0]['id']}", ADMIN_ID))
    )
    assert app.hub.list_skills() == []


# -------------------------------------------------------- contact + privacy


def test_contact_message_reaches_the_owner_and_is_stored(app):
    bot, recorder = _bot(app)
    asyncio.run(bot.hub.handle_callback(_callback("hub:contact:msg", CUSTOMER_ID)))
    asyncio.run(bot.hub.handle_text(CUSTOMER_ID, CUSTOMER_ID, "سلام، پروژه دارم"))
    assert any("پروژه دارم" in text for text in recorder.to(ADMIN_ID))
    assert any("پیامت رسید" in text for text in recorder.to(CUSTOMER_ID))
    # The notification is only a convenience; the panel lists the stored row.
    stored = app.hub.list_messages(kind="contact")
    assert [row["body"] for row in stored] == ["سلام، پروژه دارم"]
    assert stored[0]["status"] == "new"


# --------------------------------------------------------------- migrations


def test_every_screen_renders_without_error(app):
    service = app.hub
    service.add_skill("Python", "backend")
    service.add_technology("Django", "فریم‌ورک")
    service.add_record("کارشناسی", kind="education", organization="دانشگاه", period="۱۳۹۸")
    item = service.add_portfolio(
        "پروژهٔ نمونه", summary="توضیح", problem="مسئله", features="قابلیت",
        technologies="Python", demo_url="https://example.com",
        github_url="https://github.com/example/repo",
    )
    service.add_contact("email", "me@example.com", url="mailto:me@example.com")
    service.add_repository("repo", "https://github.com/example/repo", description="d")
    service.set_content("github_username", "example")
    order = service.create_order(
        ADMIN_ID, ADMIN_ID, {"title": "سفارش تست", "category": "shop"}
    )
    bot, recorder = _bot(app)

    async def flow() -> None:
        for data in (
            "hub:resume", "hub:r:intro", "hub:r:skills", "hub:r:tech",
            "hub:r:edu", "hub:r:work", f"hub:r:p:{item['id']}", "hub:orders",
            f"hub:o:{order['code']}", "hub:fwd", "hub:fwd:plans", "hub:takhfifan",
            "hub:github", "hub:contact", "hub:about", "hub:coop", "hub:coop:new",
            "hub:adm", "hub:adm:c",
            "hub:adm:sk", "hub:adm:tc", "hub:adm:rd", "hub:adm:pf",
            f"hub:adm:pf:e:{item['id']}", "hub:adm:pr", "hub:adm:pr:e:takhfifan",
            "hub:adm:ct", "hub:adm:rp", "hub:adm:od", "hub:adm:od:quoted",
            f"hub:adm:ov:{order['id']}", "hub:adm:us", "hub:adm:ms", "hub:adm:st",
        ):
            await bot.hub.handle_callback(_callback(data, ADMIN_ID))

    asyncio.run(flow())
    # Every screen produced something; no exception escaped a handler.
    assert len(recorder.sent) >= 25


def test_hub_migration_is_additive_and_idempotent(app):
    with app.db.session() as session:
        before = {
            table: session.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
            for table in ("sources", "destinations", "publication_jobs", "deliveries")
        }

    migrations.initialize(app.db.engine)
    migrations.initialize(app.db.engine)

    with app.db.session() as session:
        after = {
            table: session.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
            for table in before
        }
        version = session.execute(
            text("SELECT MAX(version) FROM schema_migrations")
        ).scalar()
    assert before == after
    assert int(version) == migrations.SCHEMA_VERSION

    tables = set(inspect(app.db.engine).get_table_names())
    for name in (
        "hub_content", "hub_skills", "hub_technologies", "hub_records",
        "hub_portfolio", "hub_products", "hub_contacts", "hub_repositories",
        "hub_users", "hub_orders", "hub_order_events", "hub_drafts",
        "hub_messages", "hub_usage", "hub_discounts",
    ):
        assert name in tables, name


def test_existing_forwarder_tables_keep_their_columns(app):
    columns = {
        row["name"] for row in inspect(app.db.engine).get_columns("destinations")
    }
    # The hub never rewrites the engine's schema; these are the legacy columns.
    assert {"external_id", "title", "enabled", "assigned_account_id"} <= columns
