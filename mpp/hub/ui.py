"""The Persian, RTL surface of the personal hub.

One place renders every screen and consumes every answer, so the owner-facing
admin screens and the customer-facing menus can never drift apart. All state
lives in :mod:`mpp.hub.service`; this module only turns it into Telegram text,
inline keyboards and the two notices (owner / customer).
"""

from __future__ import annotations

import asyncio
import html
import logging
import os
import re
import time
import urllib.parse
from typing import Any

from .service import (
    CONTACT_KINDS,
    CONTACT_PREFS,
    COOPERATION_KINDS,
    CURRENCIES,
    ORDER_CATEGORIES,
    ORDER_STATUSES,
    ORDER_STATUS_ORDER,
    RECORD_KINDS,
    SKILL_CATEGORIES,
    URGENCIES,
    WELCOME_TEXT,
    HubService,
    money,
)
from .takhfifan import format_discount, is_http_url

log = logging.getLogger(__name__)

MAIN_TITLE = "🏠 منوی اصلی"

# The six sections, laid out exactly like the card the owner drew: three rows
# of two buttons, the right column first in an RTL client. A tap opens one
# section and never starts another product.
MAIN_ROWS: tuple[tuple[tuple[str, str], ...], ...] = (
    (("💼 ثبت سفارش پروژه", "hub:order"), ("👤 رزومه من", "hub:about")),
    (("🏷 تخفیفان", "hub:takhfifan"), ("✈️ سامانه فورواردر", "hub:fwd")),
    (("💬 ارتباط با من", "hub:contact"), ("🐙 GitHub من", "hub:github")),
)
# Row four: the exam helper, alone and full width under the six sections.
# It opens an external system, so it becomes a real link only once the owner
# stores one (admin content → «لینک امتحان یار»).
MAIN_WIDE: tuple[tuple[str, str], ...] = (("📝 امتحان یار", "hub:exam"),)
# Row five: the volunteer door, right under the exam helper. It replaces the
# old «همکاری با ما» button of the forwarder card and opens the cooperation
# module of the manager bot (one group per message, real verification).
MAIN_ADD_BOTS: tuple[tuple[str, str], ...] = (("🤖 افزودن ربات‌ها به گروه", "co:menu"),)
# Utility, not a product: the owner-only door on its own row. Cooperation
# lives inside the forwarder section, and the notification switch is gone.
MAIN_EXTRA = (("⚙️ پنل مدیریت", "hub:adm"),)

# Which counter each menu action bumps (the owner's usage report).
ACTIVITY_BY_ACTION: dict[str, str] = {
    "home": "main",
    "about": "about",
    "resume": "resume",
    "r": "resume",
    "order": "order",
    "o": "order",
    "orders": "order",
    "takhfifan": "takhfifan",
    "fwd": "forwarder",
    "coop": "cooperation",
    "contact": "contact",
    "github": "github",
    "exam": "exam",
}

SECTION_LABELS: dict[str, str] = {
    "main": "منوی اصلی",
    "about": "رزومهٔ من",
    "resume": "رزومه من",
    "order": "ثبت سفارش پروژه",
    "takhfifan": "تخفیفان",
    "forwarder": "فوروارد",
    "cooperation": "همکاری با ما",
    "contact": "ارتباط با من",
    "github": "GitHub",
    "exam": "امتحان یار",
}
BACK_ROW = (("⬅️ بازگشت", "hub:home"),)
ADMIN_BACK = ("⬅️ بازگشت", "hub:adm")
ORDERS_BACK = ("📋 سفارش‌های من", "hub:orders")

# Steps that accept a file: an order attachment, a portfolio cover, a product
# image, a payment receipt for the exam helper, or the file the owner sends.
PHOTO_STEPS = (
    "admin:portfolio:cover:", "admin:product:image:", "admin:file:",
    "exam:receipt",
)

# The exam helper's two doors: a top-up (four amounts) and the APK request.
# The owner prices the top-ups in rial: the 250/500/750/1000 thousand toman
# steps are 2,500,000 through 10,000,000 rial.
EXAM_AMOUNTS: tuple[int, ...] = (2_500_000, 5_000_000, 7_500_000, 10_000_000)
EXAM_PAY_STEP = "exam:receipt"
EXAM_NAME_STEP = "exam:name"
EXAM_FAMILY_STEP = "exam:family"
EXAM_GRADE_STEP = "exam:grade"

CONTENT_LABELS: dict[str, str] = {
    "brand_name": "نام برند",
    "welcome_text": "متن خوشامد",
    "resume_intro": "معرفی شخصی",
    "resume_focus": "تخصص‌ها و زمینه‌ها",
    "resume_approach": "رویکرد کاری",
    "resume_goals": "اهداف حرفه‌ای",
    "skills_note": "یادداشت مهارت‌ها",
    "portfolio_note": "یادداشت نمونه‌کارها",
    "education_note": "یادداشت تحصیلات",
    "forwarder_intro": "معرفی فورواردر",
    "github_username": "نام کاربری GitHub",
    "github_note": "یادداشت GitHub",
    "contact_note": "یادداشت ارتباط",
    "order_intro": "متن شروع سفارش",
    "order_ack_note": "متن پس از ثبت سفارش",
    "takhfifan_feed_url": "آدرس فید تخفیفان (JSON)",
    "about_tagline": "یک‌خطی معرفی",
    "cooperation_intro": "متن همکاری با ما",
    "cooperation_offers": "شکل‌های همکاری",
    "cooperation_ack_note": "متن پس از ثبت درخواست همکاری",
    "exam_url": "لینک امتحان یار (@username یا https://…)",
    "exam_note": "معرفی امتحان یار",
}

PORTFOLIO_FIELDS: dict[str, str] = {
    "title": "نام پروژه",
    "summary": "توضیحات کوتاه",
    "problem": "هدف و مسئله",
    "features": "قابلیت‌های مهم",
    "technologies": "تکنولوژی‌ها",
    "demo_url": "لینک دمو",
    "github_url": "لینک GitHub",
    "status": "وضعیت پروژه",
    "cover": "تصویر کاور",
}

PRODUCT_FIELDS: dict[str, str] = {
    "name": "نام محصول",
    "tagline": "شعار کوتاه",
    "description": "معرفی",
    "features": "قابلیت‌ها",
    "technologies": "تکنولوژی‌ها",
    "status": "وضعیت توسعه",
    "demo_url": "لینک دمو",
    "github_url": "لینک GitHub",
    "image": "تصویر محیط برنامه",
}

ORDER_STEPS: tuple[str, ...] = (
    "title", "category", "description", "budget", "deadline", "urgency",
    "attachments", "contact", "review",
)

_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _digits(value: str) -> str:
    return (value or "").translate(_PERSIAN_DIGITS)


def _amount(value: str) -> int | None:
    """Read a user-typed amount, tolerating separators and Persian digits."""
    raw = _digits(value).replace(",", "").replace("٫", "").replace(" ", "")
    raw = raw.replace("تومان", "").replace("ریال", "").strip()
    try:
        parsed = int(float(raw))
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _rial_with_toman(value: int) -> str:
    """One amount in both currencies; the card itself is in rial."""
    return f"{money(value)} ریال ({money(value // 10)} تومان)"


def _clip(text: str, limit: int = 3800) -> str:
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _kb(rows: list[list[dict[str, Any]]]) -> dict[str, Any]:
    return {"inline_keyboard": rows}


_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,31}$")


def external_link(value: Any) -> str:
    """Read the owner's stored address as a tappable URL.

    A full http(s) address, ``t.me/<name>`` and a bare ``@username`` all work,
    because the owner types whichever they have; anything else yields no
    button rather than one that goes nowhere.
    """
    raw = str(value or "").strip()
    if not raw:
        return ""
    candidate = raw
    if candidate.lower().startswith("t.me/"):
        candidate = "https://" + candidate
    if is_http_url(candidate) and urllib.parse.urlsplit(candidate).netloc:
        return candidate
    username = raw.lstrip("@").strip()
    if _USERNAME_RE.match(username):
        return f"https://t.me/{username}"
    return ""


def _buttons(pairs) -> list[dict[str, str]]:
    return [
        {"text": label, "callback_data": code} for label, code in pairs
    ]


class HubUI:
    """Renders the hub and consumes its answers for one bot instance."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self._github_cache: dict[str, Any] = {"at": 0.0, "username": "", "repos": []}

    # ----------------------------------------------------------- primitives

    @property
    def service(self) -> HubService | None:
        return getattr(self.bot.app, "hub", None)

    @property
    def app(self):
        return self.bot.app

    async def _show(self, chat_id: Any, message_id: Any, text: str,
                    keyboard: dict[str, Any] | None,
                    parse_mode: str | None = None) -> bool:
        if message_id:
            edited = await self.bot.edit_message(
                chat_id, int(message_id), text, keyboard, parse_mode=parse_mode
            )
            if edited:
                return True
        return await self.bot.send(
            chat_id, text, reply_markup=keyboard, parse_mode=parse_mode
        ) is not None

    async def _notify_owners(self, text: str,
                             keyboard: dict[str, Any] | None = None) -> int:
        sent = 0
        for admin_id in sorted(getattr(self.bot, "admin_ids", set()) or []):
            if await self.bot.send(admin_id, text, reply_markup=keyboard) is not None:
                sent += 1
        return sent

    async def _notify_customer(self, chat_id: Any, text: str,
                               keyboard: dict[str, Any] | None = None) -> bool:
        if not chat_id:
            return False
        return await self.bot.send(chat_id, text, reply_markup=keyboard) is not None

    def is_admin(self, user_id: Any) -> bool:
        try:
            return int(user_id) in {int(value) for value in self.bot.admin_ids}
        except (TypeError, ValueError):
            return False

    def _remember_order_user(self, user_id: Any, user: dict[str, Any] | None) -> None:
        service = self.service
        if service is None:
            return
        user = user or {}
        full_name = " ".join(
            part for part in (user.get("first_name"), user.get("last_name")) if part
        ).strip()
        try:
            service.touch_user(
                user_id, username=str(user.get("username") or ""), full_name=full_name
            )
        except Exception:  # noqa: BLE001 - a screen must still render
            log.debug("hub user touch failed", exc_info=True)

    def expects_text(self, user_id: Any) -> bool:
        service = self.service
        if service is None:
            return False
        draft = service.draft(user_id)
        return bool(draft and draft.get("step"))

    def expects_photo(self, user_id: Any) -> bool:
        service = self.service
        if service is None:
            return False
        draft = service.draft(user_id) or {}
        step = str(draft.get("step") or "")
        return step == "order:attachments" or step.startswith(PHOTO_STEPS)

    # ---------------------------------------------------------------- entry

    async def start(self, chat_id: Any, user_id: Any,
                    user: dict[str, Any] | None = None) -> None:
        service = self.service
        if service is None:
            await self.bot.send(chat_id, "این بخش هنوز فعال نشده است.")
            return
        self._remember_order_user(user_id, user)
        # The owner's greeting is the whole screen: it introduces the work,
        # names the six sections and ends on the prompt above the keyboard.
        welcome = (service.get("welcome_text") or "").strip() or WELCOME_TEXT
        # One message, one keyboard: the greeting and the menu are the same
        # screen, so /start never fires a second, duplicate message.
        await self.bot.send(
            chat_id, _clip(welcome),
            reply_markup=_kb(self._main_rows(user_id)),
        )
        service.track("main")

    def _main_rows(self, user_id: Any) -> list[list[dict[str, Any]]]:
        rows = [[*_buttons(group)] for group in MAIN_ROWS]
        if MAIN_WIDE:
            rows.append(_buttons(MAIN_WIDE))
        if MAIN_ADD_BOTS:
            rows.append(_buttons(MAIN_ADD_BOTS))
        extra = list(MAIN_EXTRA)
        if not self.is_admin(user_id):
            extra = [pair for pair in extra if pair[1] != "hub:adm"]
        if extra:
            rows.append(_buttons(extra))
        return rows

    async def show_main(self, chat_id: Any, user_id: Any,
                        message_id: Any = None) -> None:
        await self._show(
            chat_id, message_id,
            f"{MAIN_TITLE}\n\n"
            "یکی از بخش‌ها را انتخاب کن. هر صفحه دکمهٔ بازگشت دارد.",
            _kb(self._main_rows(user_id)),
        )

    # ----------------------------------------------------------------- about

    async def show_about(self, chat_id: Any, message_id: Any = None) -> None:
        """The one «رزومه من» screen: the intro and the resume links together.

        The owner asked for one section instead of two, so «درباره من» and
        «رزومه من» are merged here: the summary is the introduction, and the
        deeper parts (skills, technologies, records, portfolio) are one tap
        below it, still inside the same section.
        """
        service = self.service
        content = service.content() if service else {}
        parts = ["👤 رزومهٔ من", ""]
        tagline = (content.get("about_tagline") or "").strip()
        if tagline:
            parts += [tagline, ""]
        filled = False
        intro = (content.get("resume_intro") or "").strip()
        if intro:
            filled = True
            parts += [intro, ""]
        for title, key in (
            ("چه می‌کنم", "resume_focus"),
            ("چطور کار می‌کنم", "resume_approach"),
            ("هدف", "resume_goals"),
        ):
            value = (content.get(key) or "").strip()
            if value:
                filled = True
                parts += [f"▪️ {title}", value, ""]
        rows: list[list[dict[str, Any]]] = []
        username = (content.get("github_username") or "").strip().lstrip("@")
        if username:
            # The live list (cached) is the source of truth, so a repository
            # created on GitHub appears here without the owner registering it.
            repos = await self._github_live(username)
            if not repos and service is not None:
                repos = service.list_repositories()
            if repos:
                parts += ["▪️ پروژه‌ها در GitHub", f"github.com/{username}", ""]
                for repo in repos[:3]:
                    if not repo.get("url"):
                        continue
                    rows.append([{
                        "text": f"📂 {str(repo['name'])[:30]}",
                        "url": str(repo["url"]),
                    }])
                rows.append([{
                    "text": "🐙 همهٔ پروژه‌ها در GitHub",
                    "url": f"https://github.com/{username}?tab=repositories",
                }])
            else:
                rows.append([{
                    "text": "🐙 GitHub",
                    "url": f"https://github.com/{username}",
                }])
        if not filled and not username:
            parts.append("این بخش در حال تکمیل است.")
        # The extra screens are linked only when they actually hold something.
        pairs: list[tuple[str, str]] = []
        if service is not None:
            if service.list_skills():
                pairs.append(("🧠 مهارت‌های فنی", "hub:r:skills"))
            if service.list_technologies():
                pairs.append(("🛠 تکنولوژی‌ها", "hub:r:tech"))
            if service.list_records():
                pairs.append(("🎓 تحصیلات و سوابق", "hub:r:edu"))
            if service.list_portfolio():
                pairs.append(("🖼 نمونه‌کارها", "hub:r:work"))
        for index in range(0, len(pairs), 2):
            rows.append(_buttons(tuple(pairs[index:index + 2])))
        rows += [
            _buttons((
                ("💼 ثبت سفارش پروژه", "hub:order"),
                ("💬 ارتباط با من", "hub:contact"),
            )),
            _buttons(BACK_ROW),
        ]
        await self._show(chat_id, message_id, _clip("\n".join(parts).strip()), _kb(rows))

    # --------------------------------------------------------------- resume

    async def show_resume(self, chat_id: Any, message_id: Any = None) -> None:
        """The resume link opens the merged screen, never a second header."""
        await self.show_about(chat_id, message_id)

    async def show_personal(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        content = service.content() if service else {}
        parts = ["👤 معرفی شخصی", ""]
        sections = (
            ("معرفی", "resume_intro"),
            ("تخصص‌ها و زمینه‌های فعالیت", "resume_focus"),
            ("رویکرد کاری", "resume_approach"),
            ("اهداف حرفه‌ای", "resume_goals"),
        )
        for title, key in sections:
            value = (content.get(key) or "").strip()
            if not value:
                continue
            parts += [f"▪️ {title}", value, ""]
        if len(parts) <= 2:
            parts.append("این بخش هنوز تکمیل نشده است.")
        parts.append("")
        rows = [_buttons((("⬅️ بازگشت به رزومه", "hub:resume"),)), _buttons(BACK_ROW)]
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    async def show_skills(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        skills = service.list_skills() if service else []
        parts = ["🧠 مهارت‌های فنی", ""]
        if not skills:
            parts.append("هنوز مهارتی ثبت نشده است.")
        else:
            by_category: dict[str, list[str]] = {}
            for skill in skills:
                by_category.setdefault(skill["category_label"], []).append(skill["name"])
            for category, names in by_category.items():
                parts.append(f"▪️ {category}")
                parts.append("• " + "، ".join(names))
                parts.append("")
        note = (service.get("skills_note") if service else "") or ""
        if note.strip():
            parts += ["", note.strip()]
        rows = [_buttons((("⬅️ بازگشت به رزومه", "hub:resume"),)), _buttons(BACK_ROW)]
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    async def show_technologies(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        techs = service.list_technologies() if service else []
        parts = ["🛠 تکنولوژی‌ها", ""]
        if not techs:
            parts.append("هنوز تکنولوژی‌ای ثبت نشده است.")
        else:
            groups: dict[str, list[str]] = {}
            for tech in techs:
                groups.setdefault(tech["group"], []).append(tech["name"])
            for group, names in groups.items():
                parts.append(f"▪️ {group}: " + "، ".join(names))
        rows = [_buttons((("⬅️ بازگشت به رزومه", "hub:resume"),)), _buttons(BACK_ROW)]
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    async def show_education(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        records = service.list_records() if service else []
        parts = ["🎓 تحصیلات و سوابق", ""]
        if not records:
            parts.append("هنوز سابقه‌ای ثبت نشده است.")
        else:
            for kind_code, kind_label in RECORD_KINDS.items():
                items = [row for row in records if row["kind"] == kind_code]
                if not items:
                    continue
                parts.append(f"▪️ {kind_label}")
                for row in items:
                    line = row["title"]
                    if row["organization"]:
                        line += f" — {row['organization']}"
                    if row["period"]:
                        line += f" ({row['period']})"
                    parts.append(f"• {line}")
                    if row["description"]:
                        parts.append(f"   {row['description']}")
                parts.append("")
        note = (service.get("education_note") if service else "") or ""
        if note.strip():
            parts += ["", note.strip()]
        rows = [_buttons((("⬅️ بازگشت به رزومه", "hub:resume"),)), _buttons(BACK_ROW)]
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    async def show_portfolio(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        items = service.list_portfolio() if service else []
        parts = ["🖼 نمونه‌کارها", ""]
        if not items:
            parts.append("هنوز نمونه‌کاری ثبت نشده است.")
        rows: list[list[dict[str, Any]]] = []
        for index, item in enumerate(items, start=1):
            parts.append(f"{index}) {item['title']} — {item['status']}")
            rows.append(_buttons(((f"🔎 {item['title'][:32]}", f"hub:r:p:{item['id']}"),)))
        rows += [_buttons((("⬅️ بازگشت به رزومه", "hub:resume"),)), _buttons(BACK_ROW)]
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    async def show_portfolio_item(self, chat_id: Any, item_id: int,
                                 message_id: Any = None) -> None:
        service = self.service
        item = service.get_portfolio(item_id) if service else None
        if item is None:
            await self._show(
                chat_id, message_id, "این نمونه‌کار پیدا نشد.",
                _kb([_buttons((("⬅️ نمونه‌کارها", "hub:r:work"),))]),
            )
            return
        parts = [f"🖼 {item['title']}", f"وضعیت: {item['status']}", ""]
        for title, key in (
            ("توضیحات", "summary"),
            ("هدف و مسئله", "problem"),
            ("قابلیت‌های مهم", "features"),
            ("تکنولوژی‌ها", "technologies"),
        ):
            value = (item.get(key) or "").strip()
            if value:
                parts += [f"▪️ {title}", value, ""]
        rows: list[list[dict[str, Any]]] = []
        links = []
        if item["demo_url"]:
            links.append({"text": "🌐 نسخهٔ دمو", "url": item["demo_url"]})
        if item["github_url"]:
            links.append({"text": "🐙 GitHub", "url": item["github_url"]})
        if links:
            rows.append(links)
        rows += [_buttons((("⬅️ نمونه‌کارها", "hub:r:work"),)), _buttons(BACK_ROW)]
        text = _clip("\n".join(parts).strip())
        if item["cover_file_id"]:
            sent = await self.bot.send_photo(
                chat_id, item["cover_file_id"], caption=text[:1024],
                reply_markup=_kb(rows),
            )
            if sent:
                return
        await self._show(chat_id, message_id, text, _kb(rows))

    # ---------------------------------------------------------------- order

    async def show_order_entry(self, chat_id: Any, user_id: Any,
                               message_id: Any = None) -> None:
        service = self.service
        if service is None:
            await self.bot.send(chat_id, "این بخش هنوز فعال نشده است.")
            return
        draft = service.draft(user_id) or {}
        rows: list[list[dict[str, Any]]] = []
        text = "📝 ثبت سفارش پروژه\n\n" + (service.get("order_intro") or "")
        if str(draft.get("step") or "").startswith("order:") and draft.get("data"):
            filled = len([key for key in ("title", "description") if draft["data"].get(key)])
            text += "\n\nیک سفارش نیمه‌کاره داری."
            rows.append(_buttons((("▶️ ادامهٔ سفارش", "hub:order:resume"),)))
            rows.append(_buttons((("🆕 شروع از نو", "hub:order:new"),)))
            text += f" ({filled} مورد تکمیل شده)"
        else:
            rows.append(_buttons((("🚀 شروع ثبت سفارش", "hub:order:new"),)))
        rows.append(_buttons((ORDERS_BACK,)))
        rows.append(_buttons(BACK_ROW))
        await self._show(chat_id, message_id, _clip(text), _kb(rows))

    def _progress(self, step: str) -> str:
        name = step.split(":", 1)[-1]
        if name not in ORDER_STEPS:
            return ""
        index = ORDER_STEPS.index(name) + 1
        return f"مرحلهٔ {index} از {len(ORDER_STEPS)} — {int(index * 100 / len(ORDER_STEPS))}٪"

    async def _order_ask(self, chat_id: Any, user_id: Any, step: str,
                         data: dict[str, Any]) -> None:
        service = self.service
        assert service is not None
        service.save_draft(user_id, f"order:{step}", data)
        progress = self._progress(step)
        cancel = _buttons((("✖️ لغو", "hub:order:cancel"),))
        if step == "title":
            text = f"{progress}\n\nعنوان پروژه را بنویس.\nمثال: «سایت فروشگاهی با پنل مدیریت»"
            rows = [cancel]
        elif step == "category":
            text = f"{progress}\n\nدستهٔ پروژه را انتخاب کن."
            rows = []
            pairs = [
                (label, f"hub:o:cat:{code}") for code, label in ORDER_CATEGORIES
            ]
            for index in range(0, len(pairs), 2):
                rows.append(_buttons(pairs[index:index + 2]))
            rows.append(cancel)
        elif step == "description":
            text = (
                f"{progress}\n\nنیازمندی‌ها را کامل بنویس؛ هر چه دقیق‌تر، برآورد "
                "بهتری می‌دهم.\n(حداقل ۱۰ نویسه)"
            )
            rows = [cancel]
        elif step == "budget":
            text = (
                f"{progress}\n\nبودجه را چطور اعلام می‌کنی؟\n"
                "هیچ مبلغی تحمیل نمی‌شود؛ «توافقی» هم گزینهٔ کاملی است."
            )
            rows = [
                _buttons((("مبلغ مقطوع", "hub:o:bt:fixed"), ("بازه", "hub:o:bt:range"))),
                _buttons((("توافقی", "hub:o:bt:negotiable"),)),
                cancel,
            ]
        elif step == "deadline":
            text = (
                f"{progress}\n\nزمان مورد انتظار تحویل را بنویس.\n"
                "مثال: «تا ۶ هفته» یا «عجله‌ای نیست»."
            )
            rows = [
                _buttons((("⏭ رد کردن", "hub:o:skip-deadline"),)),
                cancel,
            ]
        elif step == "urgency":
            text = f"{progress}\n\nمیزان فوریت پروژه؟"
            rows = [
                _buttons(
                    tuple((label, f"hub:o:urg:{code}") for code, label in URGENCIES.items())
                ),
                cancel,
            ]
        elif step == "attachments":
            text = (
                f"{progress}\n\nاگر فایل، تصویر یا سندی داری بفرست.\n"
                "هر فایل جداگانه ثبت می‌شود؛ حداکثر ۱۰ فایل."
            )
            rows = [
                _buttons((("⏭ رد کردن", "hub:o:skip-attach"), ("ادامه ➡️", "hub:o:next-contact"),)),
                cancel,
            ]
        elif step == "contact":
            text = f"{progress}\n\nراه ارتباطی ترجیحی‌ات چیست؟"
            rows = [
                _buttons(tuple(
                    (label, f"hub:o:cp:{code}") for code, label in CONTACT_PREFS.items()
                )),
                cancel,
            ]
        else:  # review
            text = "پیش‌نمایش سفارش\n\n" + self.order_summary(data)
            rows = [
                _buttons((("✅ ثبت نهایی", "hub:o:submit"),)),
                _buttons((("✖️ لغو", "hub:order:cancel"),)),
            ]
        await self._show(chat_id, None, _clip(text), _kb(rows))

    def order_summary(self, data: dict[str, Any]) -> str:
        category = dict(ORDER_CATEGORIES).get(str(data.get("category") or ""), "—")
        budget_type = str(data.get("budget_type") or "negotiable")
        currency = CURRENCIES.get(str(data.get("currency") or "IRR"), "تومان")
        if budget_type == "negotiable":
            budget = "توافقی"
        elif budget_type == "range":
            budget = f"{money(data.get('budget_min'))} تا {money(data.get('budget_max'))} {currency}"
        else:
            budget = f"{money(data.get('budget_min'))} {currency}"
        attachments = data.get("attachments") or []
        lines = [
            f"عنوان: {data.get('title') or '—'}",
            f"دسته: {category}",
            f"بودجه: {budget}",
            f"تحویل: {data.get('deadline') or '—'}",
            f"فوریت: {URGENCIES.get(str(data.get('urgency') or 'normal'), '—')}",
            f"پیوست: {len(attachments)} فایل" if attachments else "پیوست: —",
            f"ارتباط: {CONTACT_PREFS.get(str(data.get('contact_pref') or 'telegram'), '—')}"
            + (f" ({data['contact_value']})" if data.get("contact_value") else ""),
        ]
        description = str(data.get("description") or "").strip()
        if description:
            lines += ["", "توضیحات:", _clip(description, 900)]
        return "\n".join(lines)

    async def _order_text(self, chat_id: Any, user_id: Any, step: str,
                          data: dict[str, Any], text: str,
                          user: dict[str, Any] | None) -> None:
        service = self.service
        assert service is not None
        name = step.split(":", 1)[-1]
        if name == "title":
            value = text.strip()
            if len(value) < 3:
                await self.bot.send(chat_id, "عنوان کوتاه است؛ کمی کامل‌تر بنویس.")
                return
            data["title"] = value[:300]
            await self._order_ask(chat_id, user_id, "category", data)
        elif name == "description":
            value = text.strip()
            if len(value) < 10:
                await self.bot.send(chat_id, "توضیحات کوتاه است؛ حداقل ۱۰ نویسه بنویس.")
                return
            data["description"] = value
            await self._order_ask(chat_id, user_id, "budget", data)
        elif name == "budget_amount":
            budget_type = str(data.get("budget_type") or "fixed")
            if budget_type == "range":
                parts = [
                    chunk.strip()
                    for chunk in _digits(text).replace("تا", "-").split("-")
                    if chunk.strip()
                ]
                if len(parts) != 2:
                    await self.bot.send(
                        chat_id, "بازه را این‌طور بنویس: ۱۵۰۰۰۰۰۰-۲۵۰۰۰۰۰۰"
                    )
                    return
                low, high = _amount(parts[0]), _amount(parts[1])
                if low is None or high is None or high < low:
                    await self.bot.send(chat_id, "بازه معتبر نیست؛ دوباره بنویس.")
                    return
                data["budget_min"], data["budget_max"] = low, high
            else:
                amount = _amount(text)
                if amount is None or amount <= 0:
                    await self.bot.send(chat_id, "مبلغ معتبر نیست؛ فقط عدد بنویس.")
                    return
                data["budget_min"] = data["budget_max"] = amount
            await self._order_currency_and_continue(chat_id, user_id, data)
        elif name == "deadline":
            data["deadline"] = text.strip()[:200]
            await self._order_ask(chat_id, user_id, "urgency", data)
        elif name == "contact_value":
            value = text.strip()
            pref = str(data.get("contact_pref") or "email")
            if pref == "email" and "@" not in value:
                await self.bot.send(chat_id, "ایمیل معتبر نیست؛ دوباره بنویس.")
                return
            if pref == "phone":
                digits = _digits(value)
                if not digits.replace("+", "").isdigit() or len(digits) < 8:
                    await self.bot.send(chat_id, "شمارهٔ معتبر نیست؛ دوباره بنویس.")
                    return
            data["contact_value"] = value[:300]
            await self._order_ask(chat_id, user_id, "review", data)
        else:
            await self._order_ask(chat_id, user_id, name, data)

    async def _order_currency_and_continue(
        self, chat_id: Any, user_id: Any, data: dict[str, Any]
    ) -> None:
        service = self.service
        assert service is not None
        service.save_draft(user_id, "order:currency", data)
        await self._show(
            chat_id, None,
            f"{self._progress('budget')}\n\nواحد پول بودجه؟",
            _kb([
                _buttons(tuple(
                    (label, f"hub:o:cur:{code}") for code, label in CURRENCIES.items()
                )),
                _buttons((("✖️ لغو", "hub:order:cancel"),)),
            ]),
        )

    async def _submit_order(self, chat_id: Any, user_id: Any,
                            user: dict[str, Any] | None) -> None:
        service = self.service
        assert service is not None
        draft = service.draft(user_id) or {}
        data = draft.get("data") or {}
        full_name = " ".join(
            part for part in ((user or {}).get("first_name"), (user or {}).get("last_name"))
            if part
        ).strip()
        try:
            order = service.create_order(
                user_id, chat_id, data,
                username=str((user or {}).get("username") or ""), full_name=full_name,
            )
        except ValueError as exc:
            await self.bot.send(chat_id, f"ثبت نشد: {exc}")
            return
        service.clear_draft(user_id)
        for attachment in order["attachments"]:
            file_id = str(attachment.get("file_id") or "")
            for admin_id in sorted(self.bot.admin_ids):
                try:
                    await self.bot.send_document(admin_id, file_id)
                except Exception:  # noqa: BLE001 - the text card is enough
                    log.debug("hub attachment %s not forwarded", file_id)
        ack = (
            f"✅ سفارش ثبت شد.\n\n"
            f"شناسهٔ سفارش: {order['code']}\n"
            f"وضعیت: {order['status_label']}\n\n"
            f"{service.get('order_ack_note') or ''}\n\n"
            "وضعیت را هر زمان از «📋 سفارش‌های من» ببین."
        )
        await self.bot.send(
            chat_id, ack.strip(),
            reply_markup=_kb([
                _buttons((ORDERS_BACK,)),
                _buttons(BACK_ROW),
            ]),
        )
        card = (
            f"🆕 سفارش جدید — {order['code']}\n\n" + self.order_summary(order)
        )
        await self._notify_owners(
            _clip(card),
            _kb([
                _buttons((("📂 جزئیات", f"hub:adm:ov:{order['id']}"),)),
                _buttons((("💰 پیشنهاد قیمت", f"hub:adm:oq:{order['id']}"),)),
            ]),
        )

    async def show_orders(self, chat_id: Any, user_id: Any,
                          message_id: Any = None) -> None:
        service = self.service
        orders = service.list_orders(telegram_user_id=user_id) if service else []
        parts = ["📋 سفارش‌های من", ""]
        rows: list[list[dict[str, Any]]] = []
        if not orders:
            parts.append("هنوز سفارشی ثبت نکرده‌ای.")
        for order in orders[:15]:
            parts.append(f"{order['code']} — {order['title'][:40]}")
            parts.append(f"   وضعیت: {order['status_label']}")
            rows.append(_buttons(((f"🔎 {order['code']}", f"hub:o:{order['code']}"),)))
        rows += [
            _buttons((("📝 سفارش جدید", "hub:order:new"),)),
            _buttons(BACK_ROW),
        ]
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    def customer_order_card(self, order: dict[str, Any],
                            events: list[dict[str, Any]] | None = None) -> str:
        service = self.service
        lines = [
            f"📦 {order['code']} — {order['title']}",
            f"وضعیت: {order['status_label']}",
            f"دسته: {service.category_label(order['category']) if service else order['category_label']}",
            f"ثبت: {order['created_at']:%Y-%m-%d %H:%M}" if order.get("created_at") else "",
        ]
        if order.get("quote_amount"):
            lines += [
                "",
                "💰 پیشنهاد قیمت",
                f"مبلغ: {money(order['quote_amount'])} "
                f"{CURRENCIES.get(order['quote_currency'], '')}",
            ]
            if order.get("quote_days"):
                lines.append(f"زمان تحویل: {order['quote_days']} روز")
            if order.get("quote_note"):
                lines.append(f"توضیح: {order['quote_note']}")
        if order.get("admin_note"):
            lines.append(f"یادداشت: {order['admin_note']}")
        if events:
            visible = [row for row in events if row["visible_to_customer"]]
            if visible:
                lines += ["", "تاریخچه:"]
                for row in reversed(visible[-6:]):
                    stamp = row["created_at"].strftime("%m-%d %H:%M") if row["created_at"] else ""
                    lines.append(f"• {stamp} {row['text']}")
        return "\n".join(line for line in lines if line != "")

    async def show_customer_order(self, chat_id: Any, user_id: Any, code: str,
                                  message_id: Any = None) -> None:
        service = self.service
        order = service.get_order(code) if service else None
        if order is None or str(order["telegram_user_id"]) != str(user_id):
            await self._show(
                chat_id, message_id, "این سفارش پیدا نشد.",
                _kb([_buttons((ORDERS_BACK,)), _buttons(BACK_ROW)]),
            )
            return
        events = service.order_events(order["id"]) if service else []
        rows: list[list[dict[str, Any]]] = []
        if order["status"] in {"quoted", "priced"}:
            # The customer closes the loop: accepting the offer is their move,
            # and it is the only status a customer may set themselves.
            rows.append(_buttons((("✅ تأیید پیشنهاد", f"hub:o:accept:{order['code']}"),)))
        rows += [
            _buttons((("⬅️ سفارش‌های من", "hub:orders"),)),
            _buttons(BACK_ROW),
        ]
        await self._show(
            chat_id, message_id,
            _clip(self.customer_order_card(order, events)), _kb(rows),
        )

    # ------------------------------------------------------------ forwarder

    async def show_forwarder(self, chat_id: Any, user_id: Any,
                             message_id: Any = None) -> None:
        service = self.service
        product = service.get_product("forwarder") if service else None
        parts = ["🔄 فوروارد", ""]
        intro = (service.get("forwarder_intro") if service else "") or ""
        if intro.strip():
            parts += [_clip(intro.strip()), ""]
        if product:
            if product["description"].strip():
                parts += [product["description"].strip(), ""]
            if product["features"].strip():
                parts += ["▪️ قابلیت‌ها", product["features"].strip(), ""]
            if product["status"].strip():
                parts.append(f"وضعیت: {product['status']}")
        parts += ["", self._subscription_line(user_id)]
        parts += [
            "",
            "دو مسیر: اگر مشتری فعلی هستی، وارد پنل شو؛ اگر تازه می‌خواهی "
            "شروع کنی، پلن‌ها را ببین و ثبت‌نام کن.",
        ]
        rows = [
            _buttons((("🔑 ورود مشتریان فعلی", "hub:fwd:panel"),)),
            _buttons((("🆕 ثبت‌نام مشتریان جدید", "hub:fwd:plans"),)),
            _buttons(BACK_ROW),
        ]
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    def _subscription_line(self, user_id: Any) -> str:
        """Read-only subscription facts of an existing forwarder customer."""
        payments = getattr(self.app, "payments", None)
        customers = getattr(self.app, "customers", None)
        if payments is None or customers is None:
            return "وضعیت اشتراک: در دسترس نیست."
        try:
            # Read-only: opening the product must never register a customer.
            customer = payments.find_customer(str(user_id))
        except Exception:  # noqa: BLE001 - the product card still renders
            log.debug("_subscription_line: ignored error", exc_info=True)
            return "وضعیت اشتراک: در دسترس نیست."
        if not customer:
            return "وضعیت اشتراک: هنوز ثبت‌نام نکرده‌ای."
        try:
            overview = customers.overview(int(customer["id"]))
        except Exception:  # noqa: BLE001
            log.debug("_subscription_line: ignored error", exc_info=True)
            return "وضعیت اشتراک: در دسترس نیست."
        if not overview:
            return "وضعیت اشتراک: هنوز ثبت‌نام نکرده‌ای."
        plan = overview.get("plan_name") or "بدون پلن"
        expires = overview.get("expiration_date")
        stamp = expires.strftime("%Y-%m-%d") if expires else "—"
        return (
            "— وضعیت اشتراک —\n"
            f"پلن: {plan}\n"
            f"وضعیت: {overview.get('subscription_status_fa') or '—'}\n"
            f"اعتبار: {money(overview.get('credit_balance'))}\n"
            f"سهمیهٔ روز: {overview.get('daily_sent_count') or 0} از "
            f"{overview.get('daily_quota') or 'بی‌سقف'}\n"
            f"گروه‌های انتخابی: {overview.get('selected_groups') or 0} از "
            f"{overview.get('max_destinations') or 'بی‌سقف'}\n"
            f"انقضا: {stamp}"
        )

    async def show_plans(self, chat_id: Any, message_id: Any = None) -> None:
        plans = []
        service = getattr(self.app, "plans", None)
        if service is not None:
            try:
                plans = service.list_plans(include_inactive=False)
            except Exception:  # noqa: BLE001 - a DB hiccup must not break the menu
                log.debug("show_plans: ignored error", exc_info=True)
                plans = []
        parts = ["📊 پلن‌های اشتراک", ""]
        if not plans:
            parts.append("پلنی ثبت نشده است؛ از پنل مدیریت اضافه کن.")
        for plan in plans:
            groups = plan.get("group_limit_fa") or "بی‌سقف"
            parts.append(f"▪️ {plan['name']} — {groups} گروه")
            if plan.get("price_toman"):
                parts.append(f"   قیمت: {money(plan['price_toman'])} تومان")
            if plan.get("duration_days"):
                parts.append(f"   مدت: {plan['duration_days']} روز")
            if plan.get("note"):
                parts.append(f"   {plan['note']}")
        rows = [
            _buttons((("🚀 ثبت‌نام / تمدید", "hub:fwd:panel"),)),
            _buttons((("⬅️ فورواردر", "hub:fwd"),)),
            _buttons(BACK_ROW),
        ]
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    async def show_exam(self, chat_id: Any, message_id: Any = None) -> None:
        """The exam helper door: the owner's note and one external link.

        Nothing is registered and no funnel starts here; the button is a plain
        URL so a tap leaves for the owner's own system.
        """
        service = self.service
        content = service.content() if service else {}
        parts = ["📝 امتحان یار", ""]
        note = (content.get("exam_note") or "").strip()
        if note:
            parts += [note, ""]
        url = external_link(content.get("exam_url"))
        if url:
            parts.append("برای ورود، دکمهٔ زیر را بزن.")
        else:
            parts.append(
                "لینک امتحان یار هنوز تنظیم نشده است؛ از «⚙️ پنل مدیریت» → "
                "محتوا می‌شود آن را اضافه کرد."
            )
        rows: list[list[dict[str, Any]]] = []
        if url:
            rows.append([{"text": "🚀 ورود به امتحان یار", "url": url}])
        rows.append(_buttons((
            ("🛒 خرید اشتراک", "hub:exam:buy"),
            ("📱 دانلود APK", "hub:exam:apk"),
        )))
        rows.append(_buttons(BACK_ROW))
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    async def show_exam_buy(self, chat_id: Any, message_id: Any = None) -> None:
        """Four top-up amounts; each one is a plain button, no typing."""
        parts = [
            "🛒 خرید اشتراک امتحان یار",
            "",
            "مبلغ شارژ را انتخاب کن:",
        ]
        rows: list[list[dict[str, Any]]] = []
        for index in range(0, len(EXAM_AMOUNTS), 2):
            rows.append(_buttons(tuple(
                (
                    f"💳 {money(amount)} ریال ({money(amount // 10)} تومان)",
                    f"hub:exam:amt:{amount}",
                )
                for amount in EXAM_AMOUNTS[index:index + 2]
            )))
        rows += [
            _buttons((("⬅️ امتحان یار", "hub:exam"),)),
            _buttons(BACK_ROW),
        ]
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    async def show_exam_pay(self, chat_id: Any, user_id: Any, amount: Any,
                            message_id: Any = None) -> None:
        """One amount and the owner's card; the next picture is its receipt."""
        service = self.service
        payments = getattr(self.app, "payments", None)
        settings: dict[str, Any] = {}
        if payments is not None:
            try:
                settings = payments.settings()
            except Exception:  # noqa: BLE001 - a missing card is handled below
                log.debug("show_exam_pay: ignored error", exc_info=True)
                settings = {}
        value = int(amount or 0)
        parts = [f"💳 خرید اشتراک {money(value // 10)} تومانی امتحان یار", ""]
        configured = bool(str(settings.get("card_number") or "").strip())
        card_digits = ""
        if configured:
            card_digits = re.sub(r"\D", "", str(settings["card_number"]))
            parts += [
                f"مبلغ قابل واریز: {_rial_with_toman(value)}",
                # A <code> entity is one tap to copy in every Telegram client,
                # and the bare digits keep their order inside an RTL message
                # (a grouped number used to come out group-reversed).
                f"شمارهٔ کارت: <code>{card_digits}</code>",
                f"صاحب حساب: {html.escape(str(settings.get('card_owner') or '—'))}",
                "",
            ]
            if str(settings.get("instructions") or "").strip():
                parts += [html.escape(str(settings["instructions"]).strip()), ""]
            parts += [
                "📸 پس از واریز، تصویر رسید را همین‌جا بفرست.",
                "رسید برای مدیر فرستاده می‌شود و پس از تایید، حساب شارژ می‌شود.",
            ]
            if service is not None:
                service.save_draft(user_id, EXAM_PAY_STEP, {"amount": value})
        else:
            parts.append(
                "⚠️ شمارهٔ کارت هنوز تنظیم نشده است؛ چند دقیقهٔ دیگر دوباره "
                "امتحان کن یا با پشتیبانی هماهنگ کن."
            )
        rows: list[list[dict[str, Any]]] = []
        if card_digits:
            rows.append([{
                "text": "📋 کپی شمارهٔ کارت",
                "copy_text": {"text": card_digits},
            }])
        rows += [
            _buttons((("⬅️ انتخاب مبلغ دیگر", "hub:exam:buy"),)),
            _buttons((("⬅️ امتحان یار", "hub:exam"),)),
            _buttons(BACK_ROW),
        ]
        body = _clip("\n".join(parts))
        sent = await self._show(
            chat_id, message_id, body, _kb(rows), parse_mode="HTML"
        )
        if not sent and card_digits:
            # An older Bot API may refuse the copy button; the <code> entity
            # alone is already tap-to-copy, so the card still reaches the chat.
            plain = [
                row for row in rows
                if not any("copy_text" in button for button in row)
            ]
            await self._show(chat_id, message_id, body, _kb(plain), parse_mode="HTML")

    async def ask_exam_name(self, chat_id: Any, user_id: Any,
                            message_id: Any = None) -> None:
        """Start the APK request: name, family name, grade, then nothing."""
        service = self.service
        if service is not None:
            service.save_draft(user_id, EXAM_NAME_STEP, {})
        await self._show(
            chat_id, message_id,
            "📱 دانلود APK امتحان یار\n\n"
            "برای اینکه فایل درست برایت آماده شود، اول نام کوچک‌ات را بنویس.",
            _kb([
                _buttons((("⬅️ امتحان یار", "hub:exam"),)),
                _buttons(BACK_ROW),
            ]),
        )

    async def _exam_callback(self, chat_id: Any, user_id: Any, message_id: Any,
                             args: list[str], user: dict[str, Any]) -> None:
        """The exam helper's own little tree: home, top-up, APK request."""
        head = args[0] if args else ""
        if head == "buy":
            await self.show_exam_buy(chat_id, message_id)
            return
        if head == "amt" and len(args) > 1:
            amount = _amount(args[1]) or 0
            if amount not in EXAM_AMOUNTS:
                await self.show_exam_buy(chat_id, message_id)
                return
            await self.show_exam_pay(chat_id, user_id, amount, message_id)
            return
        if head == "apk":
            await self.ask_exam_name(chat_id, user_id, message_id)
            return
        await self.show_exam(chat_id, message_id)

    async def _exam_text(self, chat_id: Any, user_id: Any, step: str,
                         data: dict[str, Any], value: str,
                         user: dict[str, Any]) -> None:
        service = self.service
        assert service is not None
        if step == EXAM_PAY_STEP:
            await self.bot.send(
                chat_id, "📸 برای تایید خرید، تصویر رسید واریز را بفرست."
            )
            return
        if step == EXAM_NAME_STEP:
            if len(value) < 2:
                await self.bot.send(chat_id, "نام را کامل‌تر بنویس (حداقل ۲ نویسه).")
                return
            data["name"] = value[:120]
            service.save_draft(user_id, EXAM_FAMILY_STEP, data)
            await self.bot.send(chat_id, "👨‍👩‍👦 حالا نام خانوادگی‌ات را بنویس.")
            return
        if step == EXAM_FAMILY_STEP:
            if len(value) < 2:
                await self.bot.send(
                    chat_id, "نام خانوادگی را کامل‌تر بنویس (حداقل ۲ نویسه)."
                )
                return
            data["family"] = value[:120]
            service.save_draft(user_id, EXAM_GRADE_STEP, data)
            await self.bot.send(
                chat_id,
                "🎓 حالا مقطع تحصیلی‌ات را بنویس (مثلاً دهم، یازدهم، دوازدهم یا کنکور).",
            )
            return
        if step == EXAM_GRADE_STEP:
            data["grade"] = value[:80]
            await self._submit_exam_apk(chat_id, user_id, data, user)
            return

    async def _submit_exam_apk(self, chat_id: Any, user_id: Any,
                               data: dict[str, Any],
                               user: dict[str, Any] | None) -> None:
        """Store the APK request in the inbox and tell the owner to send it."""
        service = self.service
        assert service is not None
        service.clear_draft(user_id)
        user = user or {}
        full_name = " ".join(
            part for part in (user.get("first_name"), user.get("last_name")) if part
        ).strip()
        username = str(user.get("username") or "")
        name = str(data.get("name") or "").strip()
        family = str(data.get("family") or "").strip()
        grade = str(data.get("grade") or "").strip()
        person = " ".join(part for part in (name, family) if part)
        try:
            item = service.add_message(
                "exam_apk", user_id,
                "درخواست فایل APK امتحان یار\n"
                f"نام: {name}\nنام خانوادگی: {family}\nمقطع: {grade}",
                chat_id=chat_id, username=username, full_name=full_name,
                subject=f"{person} — {grade}"[:120],
            )
        except ValueError as exc:
            await self.bot.send(chat_id, f"ثبت نشد: {exc}")
            return
        await self._notify_owners(
            "📱 درخواست APK امتحان یار\n\n"
            f"نام: {name}\nنام خانوادگی: {family}\nمقطع: {grade}\n"
            f"از: {full_name or '—'}"
            + (f" / @{username}" if username else "")
            + f" (id {user_id})",
            _kb([_buttons((("📂 پاسخ در پنل", f"hub:adm:mv:{item['id']}"),))]),
        )
        await self._show(
            chat_id, None,
            "✅ ثبت شد؛ فایل APK بعد از آماده شدن برایت فرستاده می‌شود و "
            "همین‌جا تحویل می‌گیری.",
            _kb([_buttons(BACK_ROW)]),
        )

    async def _exam_receipt(self, chat_id: Any, user_id: Any,
                            draft: dict[str, Any], file_id: str,
                            message: dict[str, Any]) -> None:
        """One picture for the chosen top-up: inbox row plus the owner's chat."""
        service = self.service
        assert service is not None
        amount = int((draft.get("data") or {}).get("amount") or 0)
        service.clear_draft(user_id)
        sender = message.get("from") or {}
        full_name = " ".join(
            part for part in (sender.get("first_name"), sender.get("last_name")) if part
        ).strip()
        username = str(sender.get("username") or "")
        try:
            service.add_message(
                "exam_receipt", user_id,
                f"رسید شارژ امتحان یار — {money(amount)} ریال",
                chat_id=chat_id, username=username, full_name=full_name,
                subject=f"شارژ {money(amount)} ریال"[:120],
                contact_value=file_id,
            )
        except ValueError:
            log.debug("exam receipt row was not stored", exc_info=True)
        caption = _clip(
            "🧾 رسید شارژ امتحان یار\n\n"
            f"مبلغ: {money(amount)} ریال\n"
            f"از: {full_name or '—'}"
            + (f" / @{username}" if username else "")
            + f" (id {user_id})",
            900,
        )
        delivered = 0
        for admin_id in sorted(getattr(self.bot, "admin_ids", set()) or []):
            if await self.bot.send_photo(admin_id, file_id, caption=caption) is not None:
                delivered += 1
        if not delivered:
            # The picture could not be forwarded; the owner still learns of it
            # and the inbox keeps the request.
            await self._notify_owners(caption)
        await self._show(
            chat_id, None,
            "📸 رسید دریافت شد و برای مدیر فرستاده شد. پس از تایید، "
            "حساب امتحان یار شارژ می‌شود.",
            _kb([
                _buttons((("⬅️ امتحان یار", "hub:exam"),)),
                _buttons(BACK_ROW),
            ]),
        )

    # ------------------------------------------------------------- products

    async def show_product(self, chat_id: Any, code: str,
                           message_id: Any = None) -> None:
        service = self.service
        product = service.get_product(code) if service else None
        if product is None:
            await self._show(
                chat_id, message_id, "این محصول ثبت نشده است.",
                _kb([_buttons(BACK_ROW)]),
            )
            return
        parts = [f"🎁 {product['name']}"]
        if product["tagline"].strip():
            parts += ["", product["tagline"].strip()]
        parts.append("")
        missing = False
        for title, key in (
            ("معرفی", "description"),
            ("قابلیت‌های اصلی", "features"),
            ("تکنولوژی‌ها", "technologies"),
        ):
            value = (product.get(key) or "").strip()
            if value:
                parts += [f"▪️ {title}", value, ""]
            else:
                missing = True
        if product["status"].strip():
            parts.append(f"وضعیت توسعه: {product['status']}")
        if missing:
            parts += ["", "ℹ️ بخشی از اطلاعات این محصول از پنل مدیریت تکمیل می‌شود."]
        rows: list[list[dict[str, Any]]] = []
        links = []
        independent = code in {"forwarder", "takhfifan"}
        if product["demo_url"] and not independent:
            links.append({"text": "🌐 نسخهٔ دمو", "url": product["demo_url"]})
        if product["github_url"]:
            links.append({"text": "🐙 GitHub", "url": product["github_url"]})
        if links:
            rows.append(links)
        if independent:
            # Both products run their own independent system; this bot is only
            # the way in, so the card links straight to that system.
            if product["demo_url"]:
                rows.append([
                    {"text": "🌐 دسترسی به سامانه", "url": product["demo_url"]},
                ])
            else:
                parts += ["", "ℹ️ لینک سامانهٔ مستقل هنوز در پنل مدیریت ثبت نشده است."]
            if code == "forwarder":
                rows.append(_buttons((("📦 صفحهٔ فوروواردر", "hub:fwd"),)))
        rows += [_buttons(BACK_ROW)]
        text = _clip("\n".join(parts).strip())
        if product["image_file_id"]:
            sent = await self.bot.send_photo(
                chat_id, product["image_file_id"], caption=text[:1024],
                reply_markup=_kb(rows),
            )
            if sent:
                return
        await self._show(chat_id, message_id, text, _kb(rows))

    # ------------------------------------------------------------- takhfifan

    async def show_takhfifan(self, chat_id: Any, user_id: Any,
                             message_id: Any = None) -> None:
        """The discount feed itself, not a product introduction.

        The watcher is the source; this screen only shows the state of the
        person's own switch and the newest discounts already saved.
        """
        service = self.service
        user = service.user(user_id) if service else None
        enabled = bool((user or {}).get("takhfifan_notifications"))
        parts = [
            "🏷 تخفیفان",
            "",
            "ناظر دیجی‌کالا قیمت کالاها را رصد می‌کند و هر تخفیف تازه‌ای "
            "که پیدا کند، همین‌جا برایت می‌فرستد.",
            "",
        ]
        if enabled:
            parts.append(
                "🔔 اعلان تخفیف‌ها روشن است؛ از این به بعد هر تخفیف تازه را "
                "می‌فرستم."
            )
        else:
            parts.append(
                "🔕 اعلان تخفیف‌ها خاموش است؛ با دکمهٔ زیر روشنش کن تا "
                "تخفیف‌های تازه را بفرستم."
            )
        latest = service.recent_discounts(3) if service else []
        if latest:
            parts += ["", "آخرین تخفیف‌ها:"]
            for item in latest:
                line = f"• {item['title']}"
                if item["discount_percent"]:
                    line += f" ({item['discount_percent']}٪)"
                parts.append(line)
        elif service is not None:
            parts += ["", "هنوز تخفیفی از ناظر ثبت نشده است."]
        product = service.get_product("takhfifan") if service else None
        rows: list[list[dict[str, Any]]] = [
            _buttons(((
                "🔕 خاموش کردن اعلان تخفیف‌ها" if enabled
                else "🔔 روشن کردن اعلان تخفیف‌ها",
                "hub:tkf:notify",
            ),)),
        ]
        if product and is_http_url(product["demo_url"]):
            rows.append([{"text": "🌐 سامانهٔ تخفیفان", "url": product["demo_url"]}])
        rows.append(_buttons(BACK_ROW))
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    async def toggle_takhfifan(self, chat_id: Any, user_id: Any) -> None:
        """Flip this person's discount switch; the general one is untouched."""
        service = self.service
        if service is None:
            return
        self._remember_order_user(user_id, None)
        user = service.user(user_id) or {}
        enabled = not bool(user.get("takhfifan_notifications"))
        service.set_takhfifan_notifications(user_id, enabled)
        text = (
            "🔔 اعلان تخفیف‌های دیجی‌کالا روشن شد؛ از این به بعد هر تخفیف "
            "تازه‌ای که ناظر پیدا کند برایت می‌فرستم. تخفیف‌های قبلی "
            "فرستاده نمی‌شوند."
            if enabled
            else "🔕 اعلان تخفیف‌های دیجی‌کالا خاموش شد؛ دیگر تخفیف تازه‌ای "
            "نمی‌فرستم."
        )
        await self._show(
            chat_id, None, text,
            _kb([
                _buttons((("🔁 تغییر وضعیت", "hub:tkf:notify"),)),
                _buttons((("⬅️ تخفیفان", "hub:takhfifan"),)),
                _buttons(BACK_ROW),
            ]),
        )

    async def notify_discounts(self, items: list[dict[str, Any]]) -> int:
        """Send only the new discounts to everyone whose switch is on.

        The feed poller passes only rows it just stored, so a person who turns
        the switch on later never receives the earlier discounts.
        """
        service = self.service
        if service is None or not items:
            return 0
        recipients = service.takhfifan_recipients()
        if not recipients:
            return 0
        sent = 0
        for item in items:
            text = _clip(format_discount(item))
            url = str(item.get("url") or "")
            markup = (
                _kb([[{"text": "🛒 مشاهده در دیجی‌کالا", "url": url}]])
                if is_http_url(url) else None
            )
            for user_id in recipients:
                try:
                    if await self.bot.send(
                        user_id, text, reply_markup=markup
                    ) is not None:
                        sent += 1
                except Exception:  # noqa: BLE001 - one blocked user must not stop the rest
                    log.debug("notify_discounts: ignored error", exc_info=True)
                    continue
        return sent

    # --------------------------------------------------------------- github

    async def show_github(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        content = service.content() if service else {}
        username = (content.get("github_username") or "").strip().lstrip("@")
        parts = ["🐙 GitHub من", ""]
        rows: list[list[dict[str, Any]]] = []
        if not username:
            parts.append("نام کاربری GitHub هنوز تنظیم نشده است.")
        else:
            parts.append(f"پروفایل: github.com/{username}")
            rows.append([{
                "text": "🌐 باز کردن پروفایل GitHub",
                "url": f"https://github.com/{username}",
            }])
            # GitHub has no one-tap "star" URL; the repositories list is the
            # page where each repo carries its own Star button.
            rows.append([{
                "text": "⭐ استار دادن به مخزن‌ها",
                "url": f"https://github.com/{username}?tab=repositories",
            }])
        note = (content.get("github_note") or "").strip()
        if note:
            parts += ["", note]
        repos = await self._github_live(username) if username else []
        if not repos and service is not None:
            repos = service.list_repositories()
        if repos:
            parts += ["", "▪️ مخزن‌های مهم"]
            for repo in repos[:8]:
                line = f"• {repo['name']}"
                if repo.get("languages"):
                    line += f" — {repo['languages']}"
                parts.append(line)
                if repo.get("description"):
                    parts.append(f"   {repo['description'][:120]}")
                if repo.get("url"):
                    rows.append([{
                        "text": f"📂 {repo['name'][:32]}",
                        "url": str(repo["url"]),
                    }])
        elif username:
            parts.append("مخزنی برای نمایش پیدا نشد.")
        rows += [_buttons(BACK_ROW)]
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    #: A repository the owner creates on GitHub shows up within ten minutes;
    #: the same cache keeps a busy menu from spending the unauthenticated API
    #: quota (and makes a repeat render instant).
    GITHUB_CACHE_SECONDS = 600.0

    async def _github_live(self, username: str) -> list[dict[str, Any]]:
        """Best-effort public repository list, cached for ten minutes."""
        config = getattr(self.app, "config", None)
        if config is not None and bool(getattr(config, "mock_mode", False)):
            # Tests and mock demos never open a network socket; the stored
            # rows remain the offline fallback for them.
            return []
        cached = self._github_cache
        if (
            cached.get("username") == username
            and cached.get("repos")
            and time.monotonic() - float(cached.get("at") or 0)
            < self.GITHUB_CACHE_SECONDS
        ):
            return list(cached["repos"])
        service = self.service
        if service is None:
            return []
        # A public GitHub read needs no token; one is only ever read from the
        # environment (never from a config file, never from this source).
        token = str(os.environ.get("MPP_GITHUB_TOKEN") or "").strip()
        try:
            repos = await asyncio.to_thread(service.fetch_repositories, username, token)
        except Exception as exc:  # noqa: BLE001 - offline is not an error
            log.info("github api unavailable: %s", exc)
            return []
        self._github_cache = {"at": time.monotonic(), "username": username, "repos": repos}
        return repos

    # -------------------------------------------------------------- contact

    async def show_contact(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        links = service.list_contacts() if service else []
        parts = ["📞 ارتباط با من", ""]
        note = (service.get("contact_note") if service else "") or ""
        if note.strip():
            parts += [note.strip(), ""]
        rows: list[list[dict[str, Any]]] = []
        if not links:
            parts.append("راه ارتباطی ثبت نشده است.")
        for link in links:
            line = f"▪️ {link['label'] or link['kind_label']}: {link['value']}"
            parts.append(line)
            if link["url"]:
                rows.append([{
                    "text": f"{link['kind_label']}: {link['label'][:24]}",
                    "url": link["url"],
                }])
        rows.append(_buttons((("✉️ ارسال پیام از ربات", "hub:contact:msg"),)))
        rows.append(_buttons(BACK_ROW))
        await self._show(chat_id, message_id, _clip("\n".join(parts)), _kb(rows))

    async def _ask_contact_message(self, chat_id: Any, user_id: Any) -> None:
        service = self.service
        if service is None:
            return
        service.save_draft(user_id, "contact:message", {})
        await self._show(
            chat_id, None,
            "✉️ پیامت را بنویس؛ مستقیم برای من ارسال می‌شود.",
            _kb([_buttons((("✖️ لغو", "hub:contact"),))]),
        )

    # ----------------------------------------------------------- cooperation

    async def show_cooperation(self, chat_id: Any, user_id: Any,
                               message_id: Any = None) -> None:
        service = self.service
        content = service.content() if service else {}
        parts = ["🤝 همکاری با ما", ""]
        intro = (content.get("cooperation_intro") or "").strip()
        if intro:
            parts += [intro, ""]
        offers = (content.get("cooperation_offers") or "").strip()
        if offers:
            parts += ["▪️ شکل‌های همکاری", offers, ""]
        rows: list[list[dict[str, Any]]] = []
        draft = (service.draft(user_id) or {}) if service else {}
        if str(draft.get("step") or "").startswith("coop:") and draft.get("data"):
            parts.append("یک درخواست نیمه‌کاره داری.")
            rows.append(_buttons((("▶️ ادامهٔ درخواست", "hub:coop:resume"),)))
            rows.append(_buttons((("🆕 درخواست تازه", "hub:coop:new"),)))
        else:
            rows.append(_buttons((("📨 ثبت درخواست همکاری", "hub:coop:new"),)))
        rows.append(_buttons((("💼 ثبت سفارش پروژه", "hub:order"),)))
        rows.append(_buttons(BACK_ROW))
        await self._show(chat_id, message_id, _clip("\n".join(parts).strip()), _kb(rows))

    async def _coop_ask_kind(self, chat_id: Any, user_id: Any) -> None:
        service = self.service
        assert service is not None
        service.save_draft(user_id, "coop:kind", {})
        pairs = [
            (label, f"hub:coop:kind:{code}")
            for code, label in COOPERATION_KINDS.items()
        ]
        rows: list[list[dict[str, Any]]] = []
        for index in range(0, len(pairs), 2):
            rows.append(_buttons(pairs[index:index + 2]))
        rows.append(_buttons((("✖️ لغو", "hub:coop"),)))
        await self._show(
            chat_id, None,
            "🤝 چه شکل همکاری‌ای پیشنهاد می‌کنی؟",
            _kb(rows),
        )

    async def _coop_ask_body(self, chat_id: Any, user_id: Any,
                             data: dict[str, Any]) -> None:
        service = self.service
        assert service is not None
        service.save_draft(user_id, "coop:body", data)
        await self._show(
            chat_id, None,
            "📝 پیشنهادت را بنویس.\n\n"
            "چه کاری، با چه تجربه‌ای و در چه بازه‌ای؟ (حداقل ۲۰ نویسه)",
            _kb([_buttons((("✖️ لغو", "hub:coop"),))]),
        )

    async def _coop_ask_contact(self, chat_id: Any, user_id: Any,
                                data: dict[str, Any]) -> None:
        service = self.service
        assert service is not None
        service.save_draft(user_id, "coop:contact", data)
        await self._show(
            chat_id, None,
            "📬 راه ارتباطی خودت را بنویس.\n"
            "مثال: «@username» یا «ایمیل من: ali@example.com»",
            _kb([_buttons((("⏭ رد کردن", "hub:coop:skip-contact"),))]),
        )

    async def _submit_cooperation(self, chat_id: Any, user_id: Any,
                                  user: dict[str, Any] | None,
                                  data: dict[str, Any]) -> None:
        service = self.service
        assert service is not None
        full_name = " ".join(
            part for part in ((user or {}).get("first_name"), (user or {}).get("last_name"))
            if part
        ).strip()
        kind = str(data.get("kind_code") or "other")
        try:
            message = service.add_message(
                "cooperation", user_id, str(data.get("body") or ""),
                chat_id=chat_id,
                username=str((user or {}).get("username") or ""),
                full_name=full_name,
                subject=service.cooperation_label(kind),
                contact_value=str(data.get("contact_value") or ""),
            )
        except ValueError as exc:
            await self.bot.send(chat_id, f"ثبت نشد: {exc}")
            return
        service.clear_draft(user_id)
        card = (
            f"🤝 درخواست همکاری تازه\n\n"
            f"نوع: {message['subject']}\n"
            f"از: {full_name or '—'}"
            + (f" / @{message['username']}" if message["username"] else "")
            + f" (id {user_id})\n"
            + (f"ارتباط: {message['contact_value']}\n" if message["contact_value"] else "")
            + f"\n{_clip(message['body'], 2500)}"
        )
        await self._notify_owners(
            card,
            _kb([_buttons((("📂 بررسی درخواست", f"hub:adm:mv:{message['id']}"),))]),
        )
        note = (service.get("cooperation_ack_note") or "").strip()
        await self._show(
            chat_id, None,
            "✅ درخواست همکاری ثبت شد."
            + (f"\n\n{note}" if note else "")
            + "\n\nاگر لازم بود، خودم از همین راه پیام می‌دهم.",
            _kb([_buttons((("🤝 همکاری با ما", "hub:coop"),)), _buttons(BACK_ROW)]),
        )

    # ----------------------------------------------------------- notifications

    async def toggle_notifications(self, chat_id: Any, user_id: Any) -> None:
        service = self.service
        if service is None:
            return
        self._remember_order_user(user_id, None)
        user = service.user(user_id) or {}
        enabled = not bool(user.get("notifications", True))
        service.set_notifications(user_id, enabled)
        text = (
            "🔔 اعلان‌ها روشن شد؛ خبرها و محصولات جدید را می‌فرستم."
            if enabled
            else "🔕 اعلان‌ها خاموش شد؛ دیگر پیام اطلاع‌رسانی نمی‌فرستم."
        )
        await self._show(
            chat_id, None, text,
            _kb([
                _buttons((("🔁 تغییر وضعیت", "hub:notif"),)),
                _buttons(BACK_ROW),
            ]),
        )

    # ---------------------------------------------------------------- admin

    async def show_admin(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        stats = service.stats() if service else {}
        rows = [
            _buttons((("📝 متن‌ها و محتوا", "hub:adm:c"),)),
            _buttons((("🧠 مهارت‌ها", "hub:adm:sk"), ("🛠 تکنولوژی‌ها", "hub:adm:tc"))),
            _buttons((("🎓 تحصیلات و سوابق", "hub:adm:rd"),)),
            _buttons((("🖼 نمونه‌کارها", "hub:adm:pf"), ("📦 محصولات", "hub:adm:pr"))),
            _buttons((("📞 راه‌های ارتباط", "hub:adm:ct"), ("🐙 مخازن", "hub:adm:rp"))),
            _buttons((("📨 سفارش‌ها", "hub:adm:od"),)),
            _buttons((
                (f"📬 پیام‌های دریافتی ({stats.get('new_messages', 0)})", "hub:adm:ms"),
                ("📊 آمار و استفاده", "hub:adm:st"),
            )),
            _buttons((("👥 کاربران", "hub:adm:us"), ("📢 اطلاع‌رسانی", "hub:adm:bc"))),
            _buttons(BACK_ROW),
        ]
        text = (
            "⚙️ مدیریت مرکز برند\n\n"
            f"کاربران ربات: {stats.get('users', 0)}\n"
            f"سفارش‌ها: {stats.get('orders', 0)}\n"
            f"پیام‌های دریافتی: {stats.get('messages', 0)}"
            f" (جدید: {stats.get('new_messages', 0)})\n"
            f"بازدید بخش‌ها: {stats.get('usage_total', 0)}\n"
            f"نمونه‌کارهای فعال: {stats.get('active_portfolio', 0)} از "
            f"{stats.get('portfolio', 0)}\n\n"
            "هر بخش را انتخاب کن؛ همهٔ تغییرها فوری در ربات اعمال می‌شوند."
        )
        await self._show(chat_id, message_id, text, _kb(rows))

    async def show_messages_admin(self, chat_id: Any, message_id: Any = None,
                                  kind: str | None = None,
                                  status: str | None = None) -> None:
        service = self.service
        messages = (
            service.list_messages(kind=kind, status=status, limit=12)
            if service else []
        )
        counts = service.message_counts() if service else {"messages": 0, "new_messages": 0}
        lines = [
            f"📬 پیام‌های دریافتی ({counts['messages']})",
            f"خوانده‌نشده: {counts['new_messages']}",
            "",
        ]
        rows: list[list[dict[str, Any]]] = [
            _buttons((("همه", "hub:adm:ms"), ("🆕 جدید", "hub:adm:ms:new"))),
            _buttons((("📬 ارتباط", "hub:adm:ms:contact"), ("🤝 همکاری", "hub:adm:ms:cooperation"))),
        ]
        if not messages:
            lines.append("پیامی در این فهرست نیست.")
        for item in messages:
            icon = "🆕" if item["status"] == "new" else (
                "✅" if item["status"] == "replied" else "📖"
            )
            stamp = item["created_at"].strftime("%m-%d %H:%M") if item["created_at"] else ""
            who = item["full_name"] or item["username"] or item["telegram_user_id"]
            lines.append(f"{icon} {item['kind_label']} — {who} | {stamp}")
            if item["subject"]:
                lines.append(f"   {item['subject']}")
            lines.append(f"   {item['body'][:80]}")
            rows.append(_buttons((
                (f"{icon} {item['kind_label'][:12]} | {who[:20]}", f"hub:adm:mv:{item['id']}"),
            )))
        rows.append(_buttons((ADMIN_BACK,)))
        await self._show(chat_id, message_id, _clip("\n".join(lines)), _kb(rows))

    async def show_message_admin_detail(self, chat_id: Any, message_id_value: int,
                                        message_id: Any = None) -> None:
        service = self.service
        item = service.message(message_id_value) if service else None
        if item is None:
            await self._show(
                chat_id, message_id, "این پیام پیدا نشد.",
                _kb([_buttons((("⬅️ پیام‌ها", "hub:adm:ms"),))]),
            )
            return
        stamp = item["created_at"].strftime("%Y-%m-%d %H:%M") if item["created_at"] else "—"
        lines = [
            f"📬 {item['kind_label']}",
            f"وضعیت: {item['status_label']}",
            f"از: {item['full_name'] or '—'}"
            + (f" / @{item['username']}" if item["username"] else "")
            + f" (id {item['telegram_user_id']})",
            f"زمان: {stamp}",
        ]
        if item["subject"]:
            lines.append(f"نوع درخواست: {item['subject']}")
        if item["contact_value"]:
            lines.append(f"راه ارتباطی اعلام‌شده: {item['contact_value']}")
        lines += ["", _clip(item["body"], 2500)]
        rows = [
            _buttons((
                ("✅ بررسی‌شده", f"hub:adm:mr:{item['id']}"),
                ("✉️ پاسخ در ربات", f"hub:adm:mw:{item['id']}"),
            )),
            _buttons((("🗑 حذف", f"hub:adm:md:{item['id']}"),)),
            _buttons((("⬅️ پیام‌ها", "hub:adm:ms"),)),
        ]
        await self._show(chat_id, message_id, _clip("\n".join(lines)), _kb(rows))

    async def show_stats_admin(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        stats = service.stats() if service else {}
        usage = service.usage() if service else []
        lines = [
            "📊 آمار کاربران و استفاده", "",
            f"کاربران ربات: {stats.get('users', 0)}",
            f"سفارش‌ها: {stats.get('orders', 0)}",
        ]
        for code, label in ORDER_STATUSES.items():
            value = int((stats.get("by_status") or {}).get(code, 0) or 0)
            if value:
                lines.append(f"   • {label}: {value}")
        lines += [
            f"پیام‌ها: {stats.get('messages', 0)}"
            f" (جدید: {stats.get('new_messages', 0)})",
            "",
            "▪️ بازدید بخش‌ها",
        ]
        total = max(1, int(stats.get("usage_total") or 0))
        if not usage:
            lines.append("هنوز بازدیدی ثبت نشده است.")
        for row in usage[:12]:
            label = SECTION_LABELS.get(row["section"], row["section"])
            share = int(round(100 * int(row["hits"]) / total))
            lines.append(f"• {label}: {row['hits']} بازدید ({share}٪)")
        await self._show(
            chat_id, message_id, _clip("\n".join(lines)),
            _kb([_buttons((ADMIN_BACK,))]),
        )

    async def show_content_admin(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        content = service.content() if service else {}
        rows: list[list[dict[str, Any]]] = []
        for key, label in CONTENT_LABELS.items():
            value = (content.get(key) or "").strip()
            preview = (value[:22] + "…") if len(value) > 22 else (value or "—")
            rows.append(_buttons(((f"✏️ {label}: {preview}", f"hub:adm:c:{key}"),)))
        rows.append(_buttons((ADMIN_BACK,)))
        await self._show(
            chat_id, message_id,
            "📝 متن‌های قابل ویرایش\n\nروی هر مورد بزن و متن تازه را بفرست.",
            _kb(rows),
        )

    async def show_skill_admin(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        skills = service.list_skills(active_only=False) if service else []
        rows = [[{"text": "➕ افزودن مهارت", "callback_data": "hub:adm:sk:add"}]]
        for skill in skills:
            rows.append(_buttons((
                (f"🗑 {skill['name'][:28]} ({skill['category_label'][:14]})",
                 f"hub:adm:sk:del:{skill['id']}"),
            )))
        rows.append(_buttons((ADMIN_BACK,)))
        text = f"🧠 مهارت‌ها ({len(skills)})\n\n" + (
            "\n".join(f"• {row['name']} — {row['category_label']}" for row in skills)
            or "هنوز مهارتی ثبت نشده است."
        )
        await self._show(chat_id, message_id, _clip(text), _kb(rows))

    async def show_tech_admin(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        techs = service.list_technologies(active_only=False) if service else []
        rows = [[{"text": "➕ افزودن تکنولوژی", "callback_data": "hub:adm:tc:add"}]]
        for tech in techs:
            rows.append(_buttons((
                (f"🗑 {tech['name'][:30]} ({tech['group'][:14]})",
                 f"hub:adm:tc:del:{tech['id']}"),
            )))
        rows.append(_buttons((ADMIN_BACK,)))
        text = f"🛠 تکنولوژی‌ها ({len(techs)})\n\n" + (
            "\n".join(f"• {row['name']} — {row['group']}" for row in techs)
            or "هنوز تکنولوژی‌ای ثبت نشده است."
        )
        await self._show(chat_id, message_id, _clip(text), _kb(rows))

    async def show_record_admin(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        records = service.list_records(active_only=False) if service else []
        rows: list[list[dict[str, Any]]] = []
        for code, label in RECORD_KINDS.items():
            rows.append(_buttons(((f"➕ افزودن {label}", f"hub:adm:rd:add:{code}"),)))
        for record in records:
            rows.append(_buttons((
                (f"🗑 {record['title'][:34]}", f"hub:adm:rd:del:{record['id']}"),
            )))
        rows.append(_buttons((ADMIN_BACK,)))
        text = f"🎓 تحصیلات و سوابق ({len(records)})\n\n" + (
            "\n".join(
                f"• [{row['kind_label']}] {row['title']} — "
                f"{row['organization']} {row['period']}".strip()
                for row in records
            ) or "هنوز سابقه‌ای ثبت نشده است."
        )
        await self._show(chat_id, message_id, _clip(text), _kb(rows))

    async def show_portfolio_admin(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        items = service.list_portfolio(active_only=False) if service else []
        rows = [[{"text": "➕ نمونه‌کار جدید", "callback_data": "hub:adm:pf:new"}]]
        for item in items:
            mark = "✅" if item["active"] else "⏸"
            rows.append(_buttons((
                (f"{mark} {item['title'][:26]}", f"hub:adm:pf:e:{item['id']}"),
                ("⬆️", f"hub:adm:pf:u:{item['id']}"),
                ("⬇️", f"hub:adm:pf:w:{item['id']}"),
            )))
        rows.append(_buttons((ADMIN_BACK,)))
        text = f"🖼 نمونه‌کارها ({len(items)})\n\nهر مورد را باز کن تا فیلدها را ویرایش کنی."
        await self._show(chat_id, message_id, text, _kb(rows))

    async def show_portfolio_editor(self, chat_id: Any, item_id: int,
                                    message_id: Any = None) -> None:
        service = self.service
        item = service.get_portfolio(item_id) if service else None
        if item is None:
            await self._show(
                chat_id, message_id, "نمونه‌کار پیدا نشد.",
                _kb([_buttons((("⬅️ نمونه‌کارها", "hub:adm:pf"),))]),
            )
            return
        rows: list[list[dict[str, Any]]] = []
        pairs = [
            (label, f"hub:adm:pf:f:{item_id}:{key}")
            for key, label in PORTFOLIO_FIELDS.items()
        ]
        for index in range(0, len(pairs), 2):
            rows.append(_buttons(pairs[index:index + 2]))
        rows.append(_buttons((
            ("⏸ غیرفعال" if item["active"] else "▶️ فعال", f"hub:adm:pf:t:{item_id}"),
            ("🗑 حذف", f"hub:adm:pf:d:{item_id}"),
        )))
        rows.append(_buttons((("⬅️ نمونه‌کارها", "hub:adm:pf"),)))
        text = (
            f"🖼 {item['title']}\n\n"
            + "\n".join(
                f"▪️ {label}: {(item.get(key) or '—')[:120]}"
                for key, label in PORTFOLIO_FIELDS.items()
                if key != "cover"
            )
            + f"\n▪️ کاور: {'ثبت شده' if item['cover_file_id'] else 'ندارد'}"
            + f"\n▪️ وضعیت نمایش: {'فعال' if item['active'] else 'غیرفعال'}"
        )
        await self._show(chat_id, message_id, _clip(text), _kb(rows))

    async def show_product_admin(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        products = service.list_products(active_only=False) if service else []
        rows = [
            _buttons(((f"📦 {product['name'][:26]}", f"hub:adm:pr:e:{product['code']}"),))
            for product in products
        ]
        rows.append(_buttons((ADMIN_BACK,)))
        await self._show(
            chat_id, message_id,
            "📦 محصولات\n\nهر محصول را باز کن و اطلاعاتش را ویرایش کن.",
            _kb(rows),
        )

    async def show_product_editor(self, chat_id: Any, code: str,
                                  message_id: Any = None) -> None:
        service = self.service
        product = service.get_product(code) if service else None
        if product is None:
            await self._show(
                chat_id, message_id, "محصول پیدا نشد.",
                _kb([_buttons((("⬅️ محصولات", "hub:adm:pr"),))]),
            )
            return
        rows: list[list[dict[str, Any]]] = []
        pairs = [
            (label, f"hub:adm:pr:f:{code}:{key}") for key, label in PRODUCT_FIELDS.items()
        ]
        for index in range(0, len(pairs), 2):
            rows.append(_buttons(pairs[index:index + 2]))
        rows.append(_buttons((("⬅️ محصولات", "hub:adm:pr"),)))
        text = (
            f"📦 {product['name']}\n\n" + "\n".join(
                f"▪️ {label}: {(product.get(key) or '—')[:100]}"
                for key, label in PRODUCT_FIELDS.items() if key != "image"
            )
            + f"\n▪️ تصویر: {'ثبت شده' if product['image_file_id'] else 'ندارد'}"
        )
        await self._show(chat_id, message_id, _clip(text), _kb(rows))

    async def show_contact_admin(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        links = service.list_contacts(active_only=False) if service else []
        rows: list[list[dict[str, Any]]] = []
        for code, label in CONTACT_KINDS.items():
            rows.append(_buttons(((f"➕ {label}", f"hub:adm:ct:add:{code}"),)))
        for link in links:
            rows.append(_buttons((
                (f"🗑 {link['kind_label']}: {link['label'][:24]}",
                 f"hub:adm:ct:del:{link['id']}"),
            )))
        rows.append(_buttons((ADMIN_BACK,)))
        text = f"📞 راه‌های ارتباط ({len(links)})\n\n" + (
            "\n".join(f"• {row['kind_label']}: {row['value']}" for row in links)
            or "هنوز راهی ثبت نشده است."
        )
        await self._show(chat_id, message_id, _clip(text), _kb(rows))

    async def show_repo_admin(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        repos = service.list_repositories(active_only=False) if service else []
        rows = [[{"text": "➕ افزودن مخزن", "callback_data": "hub:adm:rp:add"}]]
        for repo in repos:
            rows.append(_buttons((
                (f"🗑 {repo['name'][:32]}", f"hub:adm:rp:del:{repo['id']}"),
            )))
        rows.append(_buttons((ADMIN_BACK,)))
        text = f"🐙 مخازن GitHub ({len(repos)})\n\n" + (
            "\n".join(f"• {row['name']} — {row['url']}" for row in repos)
            or "مخزنی ثبت نشده است."
        )
        await self._show(chat_id, message_id, _clip(text), _kb(rows))

    async def show_order_admin(self, chat_id: Any, message_id: Any = None,
                               status: str | None = None) -> None:
        service = self.service
        orders = service.list_orders(status=status, limit=20) if service else []
        rows: list[list[dict[str, Any]]] = []
        filters = [("همه", "hub:adm:od")]
        filters += [(label, f"hub:adm:od:{code}") for code, label in ORDER_STATUSES.items()]
        for index in range(0, len(filters), 3):
            rows.append(_buttons(filters[index:index + 3]))
        for order in orders:
            rows.append(_buttons((
                (f"{order['code']} {order['title'][:20]} | {order['status_label']}",
                 f"hub:adm:ov:{order['id']}"),
            )))
        rows.append(_buttons((ADMIN_BACK,)))
        header = (
            f"📨 سفارش‌ها ({len(orders)})"
            + (f" — {service.status_label(status)}" if status and service else "")
        )
        await self._show(chat_id, message_id, header, _kb(rows))

    async def show_order_admin_detail(self, chat_id: Any, order_id: int,
                                      message_id: Any = None) -> None:
        service = self.service
        order = service.get_order(order_id) if service else None
        if order is None:
            await self._show(
                chat_id, message_id, "سفارش پیدا نشد.",
                _kb([_buttons((("⬅️ سفارش‌ها", "hub:adm:od"),))]),
            )
            return
        events = service.order_events(order["id"]) if service else []
        lines = [
            f"📦 {order['code']} — {order['title']}",
            f"وضعیت: {order['status_label']}",
            f"دسته: {order['category_label']}",
            f"کاربر: {order['full_name'] or '—'}"
            + (f" / @{order['username']}" if order['username'] else "")
            + f" (id {order['telegram_user_id']})",
            f"ثبت: {order['created_at']:%Y-%m-%d %H:%M}" if order.get("created_at") else "",
            "",
            f"بودجه: {order['budget_type_label']} — "
            + (
                "توافقی" if order["budget_type"] == "negotiable"
                else f"{money(order['budget_min'])} تا {money(order['budget_max'])} "
                     f"{order['currency_label']}"
            ),
            f"تحویل: {order['deadline'] or '—'} | فوریت: {order['urgency_label']}",
            f"ارتباط: {order['contact_pref_label']}"
            + (f" — {order['contact_value']}" if order["contact_value"] else ""),
            f"پیوست: {len(order['attachments'])} فایل",
            "",
            "توضیحات:",
            _clip(order["description"], 700) or "—",
        ]
        if order["quote_amount"]:
            lines += [
                "",
                f"💰 پیشنهاد: {money(order['quote_amount'])} "
                f"{CURRENCIES.get(order['quote_currency'], '')}"
                + (f" | {order['quote_days']} روز" if order["quote_days"] else ""),
            ]
        if events:
            lines += ["", "تاریخچه:"]
            for event in events[:5]:
                stamp = event["created_at"].strftime("%m-%d %H:%M") if event["created_at"] else ""
                lines.append(f"• {stamp} {event['text'][:90]}")
        rows: list[list[dict[str, Any]]] = []
        statuses = [
            (ORDER_STATUSES[code], f"hub:adm:os:{order['id']}:{code}")
            for code in ORDER_STATUS_ORDER
        ]
        for index in range(0, len(statuses), 3):
            rows.append(_buttons(statuses[index:index + 3]))
        rows.append(_buttons((
            ("💰 پیشنهاد قیمت", f"hub:adm:oq:{order['id']}"),
            ("✉️ پیام به مشتری", f"hub:adm:om:{order['id']}"),
        )))
        rows.append(_buttons((("📎 ارسال فایل", f"hub:adm:of:{order['id']}"),)))
        rows.append(_buttons((("⬅️ سفارش‌ها", "hub:adm:od"),)))
        await self._show(chat_id, message_id, _clip("\n".join(lines)), _kb(rows))

    async def show_users_admin(self, chat_id: Any, message_id: Any = None) -> None:
        service = self.service
        users = service.list_users(limit=15) if service else []
        total = service.user_count() if service else 0
        lines = [f"👥 کاربران ربات ({total})", ""]
        if not users:
            lines.append("هنوز کسی ربات را باز نکرده است.")
        for user in users:
            stamp = (
                user["last_seen_at"].strftime("%m-%d %H:%M")
                if user.get("last_seen_at") else "—"
            )
            lines.append(
                f"• {user['full_name'] or '—'}"
                + (f" / @{user['username']}" if user["username"] else "")
                + f" (id {user['telegram_user_id']})"
                + f" | اعلان: {'روشن' if user['notifications'] else 'خاموش'}"
                + " | تخفیفان: "
                + ("روشن" if user.get("takhfifan_notifications") else "خاموش")
                + f" | آخرین بازدید: {stamp}"
            )
        rows = [_buttons((ADMIN_BACK,))]
        await self._show(chat_id, message_id, _clip("\n".join(lines)), _kb(rows))

    async def show_broadcast(self, chat_id: Any, user_id: Any) -> None:
        service = self.service
        count = len(service.notification_recipients()) if service else 0
        if service is not None:
            service.save_draft(user_id, "admin:broadcast", {})
        await self._show(
            chat_id, None,
            "📢 اطلاع‌رسانی\n\n"
            f"پیام برای {count} کاربری که اعلان را روشن گذاشته‌اند ارسال می‌شود.\n"
            "متن پیام را بفرست.",
            _kb([_buttons((("✖️ لغو", "hub:adm"),))]),
        )

    async def _run_broadcast(self, chat_id: Any, text: str) -> None:
        service = self.service
        assert service is not None
        recipients = service.notification_recipients()
        sent = 0
        for user_id in recipients:
            try:
                if await self.bot.send(user_id, text) is not None:
                    sent += 1
            except Exception:  # noqa: BLE001 - a blocked user must not stop the rest
                log.debug("_run_broadcast: ignored error", exc_info=True)
                continue
        await self._show(
            chat_id, None,
            f"📢 پیام برای {sent} کاربر از {len(recipients)} ارسال شد.",
            _kb([_buttons((ADMIN_BACK,))]),
        )

    # ------------------------------------------------------------- callbacks

    async def handle_callback(self, callback: dict[str, Any]) -> bool:
        data = str(callback.get("data") or "")
        if not data.startswith("hub:"):
            return False
        message = callback.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        message_id = message.get("message_id")
        user = callback.get("from") or {}
        user_id = user.get("id")
        if not chat_id or not user_id:
            return True
        service = self.service
        if service is None:
            await self.answer_callback(callback, "این بخش فعال نیست")
            return True
        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else "home"
        args = parts[2:]

        # Every hub callback is answered so the client never shows a spinner.
        await self.answer_callback(callback, "")

        # One counter per section, bumped from a single place so the owner's
        # usage report cannot drift from what the menu actually opens.
        section = ACTIVITY_BY_ACTION.get(action)
        if section:
            service.track(section)

        if action == "home":
            await self.show_main(chat_id, user_id, message_id)
            return True
        if action == "about":
            await self.show_about(chat_id, message_id)
            return True
        if action == "resume":
            await self.show_resume(chat_id, message_id)
            return True
        if action == "coop":
            await self._coop_callback(chat_id, user_id, message_id, user, args)
            return True
        if action == "r":
            await self._resume_callback(chat_id, message_id, args)
            return True
        if action == "order":
            await self._order_callback(chat_id, user_id, message_id, user, args)
            return True
        if action == "o":
            await self._order_step_callback(chat_id, user_id, message_id, user, args)
            return True
        if action == "orders":
            await self.show_orders(chat_id, user_id, message_id)
            return True
        if action == "fwd":
            if args[:1] == ["panel"]:
                await self.bot.control_panel.start(chat_id, user_id, user=user)
            elif args[:1] == ["plans"]:
                await self.show_plans(chat_id, message_id)
            else:
                await self.show_forwarder(chat_id, user_id, message_id)
            return True
        if action == "takhfifan":
            await self.show_takhfifan(chat_id, user_id, message_id)
            return True
        if action == "tkf":
            if args[:1] == ["notify"]:
                await self.toggle_takhfifan(chat_id, user_id)
            else:
                await self.show_takhfifan(chat_id, user_id, message_id)
            return True
        if action == "github":
            await self.show_github(chat_id, message_id)
            return True
        if action == "exam":
            await self._exam_callback(chat_id, user_id, message_id, args, user)
            return True
        if action == "contact":
            if args[:1] == ["msg"]:
                await self._ask_contact_message(chat_id, user_id)
            else:
                await self.show_contact(chat_id, message_id)
            return True
        if action == "notif":
            await self.toggle_notifications(chat_id, user_id)
            return True
        if action == "adm":
            if not self.is_admin(user_id):
                await self.show_main(chat_id, user_id, message_id)
                return True
            await self._admin_callback(chat_id, user_id, message_id, args)
            return True
        await self.show_main(chat_id, user_id, message_id)
        return True

    async def answer_callback(self, callback: dict[str, Any], text: str) -> None:
        callback_id = str(callback.get("id") or "")
        if not callback_id:
            return
        try:
            await asyncio.to_thread(
                self.bot._call, "answerCallbackQuery",
                {"callback_query_id": callback_id, "text": text[:200]},
            )
        except Exception:  # noqa: BLE001 - cosmetic
            log.debug("hub answerCallbackQuery failed", exc_info=True)

    async def _coop_callback(self, chat_id: Any, user_id: Any, message_id: Any,
                             user: dict[str, Any], args: list[str]) -> None:
        service = self.service
        assert service is not None
        what = args[0] if args else ""
        if what == "new":
            await self._coop_ask_kind(chat_id, user_id)
        elif what == "resume":
            draft = service.draft(user_id) or {}
            data = draft.get("data") or {}
            step = str(draft.get("step") or "coop:kind").split(":", 1)[-1]
            if step == "body":
                await self._coop_ask_body(chat_id, user_id, data)
            elif step == "contact":
                await self._coop_ask_contact(chat_id, user_id, data)
            elif data.get("kind_code"):
                await self._coop_ask_body(chat_id, user_id, data)
            else:
                await self._coop_ask_kind(chat_id, user_id)
        elif what == "kind" and len(args) > 1 and args[1] in COOPERATION_KINDS:
            draft = service.draft(user_id) or {}
            data = dict(draft.get("data") or {}) if str(draft.get("step") or "").startswith("coop:") else {}
            data["kind_code"] = args[1]
            await self._coop_ask_body(chat_id, user_id, data)
        elif what == "skip-contact":
            draft = service.draft(user_id) or {}
            data = dict(draft.get("data") or {})
            data["contact_value"] = ""
            await self._submit_cooperation(chat_id, user_id, user, data)
        else:
            service.clear_draft(user_id)
            await self.show_cooperation(chat_id, user_id, message_id)

    async def _resume_callback(self, chat_id: Any, message_id: Any,
                               args: list[str]) -> None:
        what = args[0] if args else "intro"
        if what == "intro":
            await self.show_personal(chat_id, message_id)
        elif what == "skills":
            await self.show_skills(chat_id, message_id)
        elif what == "tech":
            await self.show_technologies(chat_id, message_id)
        elif what == "edu":
            await self.show_education(chat_id, message_id)
        elif what == "work":
            await self.show_portfolio(chat_id, message_id)
        elif what == "p" and len(args) > 1 and args[1].isdigit():
            await self.show_portfolio_item(chat_id, int(args[1]), message_id)
        else:
            await self.show_resume(chat_id, message_id)

    async def _order_callback(self, chat_id: Any, user_id: Any, message_id: Any,
                              user: dict[str, Any], args: list[str]) -> None:
        service = self.service
        assert service is not None
        what = args[0] if args else ""
        if what == "new":
            service.save_draft(user_id, "order:title", {})
            await self._order_ask(chat_id, user_id, "title", {})
        elif what == "resume":
            draft = service.draft(user_id) or {}
            step = str(draft.get("step") or "order:title").split(":", 1)[-1]
            if step == "currency":
                await self._order_currency_and_continue(
                    chat_id, user_id, draft.get("data") or {}
                )
            else:
                await self._order_ask(chat_id, user_id, step, draft.get("data") or {})
        elif what == "cancel":
            service.clear_draft(user_id)
            await self.show_main(chat_id, user_id, message_id)
        else:
            await self.show_order_entry(chat_id, user_id, message_id)

    async def _order_step_callback(self, chat_id: Any, user_id: Any, message_id: Any,
                                   user: dict[str, Any], args: list[str]) -> None:
        service = self.service
        assert service is not None
        draft = service.draft(user_id) or {}
        data = draft.get("data") or {}
        kind = args[0] if args else ""

        if kind == "accept" and len(args) > 1:
            order = service.get_order(args[1])
            if order is None or str(order["telegram_user_id"]) != str(user_id):
                await self._show(
                    chat_id, None, "این سفارش پیدا نشد.",
                    _kb([_buttons((ORDERS_BACK,))]),
                )
                return
            if order["status"] not in {"quoted", "priced"}:
                await self._show(
                    chat_id, None, "این سفارش در وضعیت قابل تأیید نیست.",
                    _kb([_buttons((ORDERS_BACK,))]),
                )
                return
            service.set_status(
                order["id"], "accepted", actor=f"customer:{user_id}",
                note="مشتری پیشنهاد را تأیید کرد",
            )
            await self._notify_owners(
                f"✅ مشتری پیشنهاد را تأیید کرد — {order['code']}"
            )
            await self.show_customer_order(chat_id, user_id, order["code"], None)
            return
        if kind == "cat" and len(args) > 1:
            data["category"] = args[1]
            await self._order_ask(chat_id, user_id, "description", data)
        elif kind == "bt" and len(args) > 1:
            data["budget_type"] = args[1]
            if args[1] == "negotiable":
                data["budget_min"] = data["budget_max"] = None
                await self._order_ask(chat_id, user_id, "deadline", data)
            else:
                service.save_draft(user_id, "order:budget_amount", data)
                hint = (
                    "بازه را این‌طور بنویس: ۱۵۰۰۰۰۰۰-۲۵۰۰۰۰۰۰"
                    if args[1] == "range"
                    else "مبلغ را به عدد بنویس. مثال: 20000000"
                )
                await self._show(
                    chat_id, None,
                    f"{self._progress('budget')}\n\n{hint}",
                    _kb([_buttons((("✖️ لغو", "hub:order:cancel"),))]),
                )
        elif kind == "cur" and len(args) > 1:
            data["currency"] = args[1]
            await self._order_ask(chat_id, user_id, "deadline", data)
        elif kind == "skip-deadline":
            data["deadline"] = ""
            await self._order_ask(chat_id, user_id, "urgency", data)
        elif kind == "urg" and len(args) > 1:
            data["urgency"] = args[1]
            await self._order_ask(chat_id, user_id, "attachments", data)
        elif kind == "skip-attach":
            await self._order_ask(chat_id, user_id, "contact", data)
        elif kind == "next-contact":
            await self._order_ask(chat_id, user_id, "contact", data)
        elif kind == "cp" and len(args) > 1:
            pref = args[1]
            data["contact_pref"] = pref
            if pref == "telegram":
                data["contact_value"] = (
                    f"@{user.get('username')}" if user.get("username") else str(user_id)
                )
                await self._order_ask(chat_id, user_id, "review", data)
            else:
                service.save_draft(user_id, "order:contact_value", data)
                label = "ایمیل" if pref == "email" else "شمارهٔ تلفن"
                await self._show(
                    chat_id, None,
                    f"{self._progress('contact')}\n\n{label} خود را بنویس.",
                    _kb([_buttons((("✖️ لغو", "hub:order:cancel"),))]),
                )
        elif kind == "submit":
            await self._submit_order(chat_id, user_id, user)
        elif kind and service.get_order(kind) is not None:
            # A button of "📋 سفارش‌های من" carries the order code; without
            # this branch the tap fell back to the entry screen.
            await self.show_customer_order(chat_id, user_id, kind, message_id)
        else:
            await self.show_order_entry(chat_id, user_id, message_id)

    async def _admin_callback(self, chat_id: Any, user_id: Any, message_id: Any,
                              args: list[str]) -> None:
        service = self.service
        assert service is not None
        what = args[0] if args else ""
        if what == "c":
            key = args[1] if len(args) > 1 else ""
            if key not in CONTENT_LABELS:
                await self.show_content_admin(chat_id, message_id)
                return
            service.save_draft(user_id, f"admin:content:{key}", {})
            current = service.get(key)
            await self._show(
                chat_id, None,
                f"✏️ {CONTENT_LABELS[key]}\n\nمقدار فعلی:\n{_clip(current, 1200) or '—'}"
                "\n\nمتن تازه را بفرست.",
                _kb([_buttons((("⬅️ محتوا", "hub:adm:c"),))]),
            )
            return
        if what == "sk":
            await self._skill_admin_callback(chat_id, user_id, message_id, args)
            return
        if what == "tc":
            await self._tech_admin_callback(chat_id, user_id, message_id, args)
            return
        if what == "rd":
            await self._record_admin_callback(chat_id, user_id, message_id, args)
            return
        if what == "pf":
            await self._portfolio_admin_callback(chat_id, user_id, message_id, args)
            return
        if what == "pr":
            await self._product_admin_callback(chat_id, user_id, message_id, args)
            return
        if what == "ct":
            await self._contact_admin_callback(chat_id, user_id, message_id, args)
            return
        if what == "rp":
            await self._repo_admin_callback(chat_id, user_id, message_id, args)
            return
        if what == "od":
            status = args[1] if len(args) > 1 and args[1] != "all" else None
            await self.show_order_admin(chat_id, message_id, status)
            return
        if what == "ov" and len(args) > 1 and args[1].isdigit():
            await self.show_order_admin_detail(chat_id, int(args[1]), message_id)
            return
        if what == "os" and len(args) > 2 and args[1].isdigit():
            await self._admin_set_status(chat_id, int(args[1]), args[2])
            return
        if what == "oq" and len(args) > 1 and args[1].isdigit():
            service.save_draft(user_id, f"admin:quote:{args[1]}", {})
            await self._show(
                chat_id, None,
                "💰 مبلغ پیشنهادی را به تومان بنویس.\nمثال: 25000000\n"
                "(در صورت نیاز روز تحویل را هم اضافه کن: 25000000 | 30)",
                _kb([_buttons((("⬅️ سفارش", f"hub:adm:ov:{args[1]}"),))]),
            )
            return
        if what == "of" and len(args) > 1 and args[1].isdigit():
            service.save_draft(user_id, f"admin:file:{args[1]}", {})
            await self._show(
                chat_id, None,
                "📎 فایل یا تصویر را بفرست؛ همان‌جا برای مشتری ارسال می‌شود.",
                _kb([_buttons((("⬅️ سفارش", f"hub:adm:ov:{args[1]}"),))]),
            )
            return
        if what == "om" and len(args) > 1 and args[1].isdigit():
            service.save_draft(user_id, f"admin:message:{args[1]}", {})
            await self._show(
                chat_id, None,
                "✉️ پیام برای مشتری را بنویس؛ همان‌جا در ربات دریافت می‌کند.",
                _kb([_buttons((("⬅️ سفارش", f"hub:adm:ov:{args[1]}"),))]),
            )
            return
        if what == "ms":
            kind = args[1] if len(args) > 1 and args[1] in {"contact", "cooperation"} else None
            status = args[1] if len(args) > 1 and args[1] in {"new", "read", "replied"} else None
            await self.show_messages_admin(chat_id, message_id, kind=kind, status=status)
            return
        if what == "mv" and len(args) > 1 and args[1].isdigit():
            await self.show_message_admin_detail(chat_id, int(args[1]), message_id)
            return
        if what == "mr" and len(args) > 1 and args[1].isdigit():
            service.set_message_status(int(args[1]), "read")
            await self.show_message_admin_detail(chat_id, int(args[1]), None)
            return
        if what == "mw" and len(args) > 1 and args[1].isdigit():
            service.save_draft(user_id, f"admin:reply:{args[1]}", {})
            item = service.message(int(args[1])) or {}
            where = "به همین چت" if item.get("chat_id") else "به کاربر"
            await self._show(
                chat_id, None,
                f"✉️ پاسخ {where} ارسال می‌شود. متن پاسخ را بنویس.",
                _kb([_buttons((("⬅️ پیام", f"hub:adm:mv:{args[1]}"),))]),
            )
            return
        if what == "md" and len(args) > 1 and args[1].isdigit():
            service.delete_message(int(args[1]))
            await self.show_messages_admin(chat_id, None)
            return
        if what == "st":
            await self.show_stats_admin(chat_id, message_id)
            return
        if what == "us":
            await self.show_users_admin(chat_id, message_id)
            return
        if what == "bc":
            await self.show_broadcast(chat_id, user_id)
            return
        await self.show_admin(chat_id, message_id)

    async def _skill_admin_callback(self, chat_id: Any, user_id: Any, message_id: Any,
                                    args: list[str]) -> None:
        service = self.service
        assert service is not None
        if args[1:2] == ["add"]:
            service.save_draft(user_id, "admin:skill:add", {})
            pairs = [
                (label, f"hub:adm:sk:cat:{code}")
                for code, label in SKILL_CATEGORIES.items()
            ]
            rows = []
            for index in range(0, len(pairs), 2):
                rows.append(_buttons(pairs[index:index + 2]))
            rows.append(_buttons((("⬅️ مهارت‌ها", "hub:adm:sk"),)))
            await self._show(
                chat_id, None, "🧠 دستهٔ مهارت را انتخاب کن.", _kb(rows)
            )
            return
        if args[1:2] == ["cat"] and len(args) > 2:
            service.save_draft(user_id, f"admin:skill:name:{args[2]}", {})
            await self._show(
                chat_id, None,
                "نام مهارت را بنویس.\nمثال: «Python» یا «طراحی رابط کاربری»",
                _kb([_buttons((("⬅️ مهارت‌ها", "hub:adm:sk"),))]),
            )
            return
        if args[1:2] == ["del"] and len(args) > 2 and args[2].isdigit():
            service.delete_skill(int(args[2]), actor=f"owner:{user_id}")
            await self.show_skill_admin(chat_id, None)
            return
        await self.show_skill_admin(chat_id, message_id)

    async def _tech_admin_callback(self, chat_id: Any, user_id: Any, message_id: Any,
                                   args: list[str]) -> None:
        service = self.service
        assert service is not None
        if args[1:2] == ["add"]:
            service.save_draft(user_id, "admin:tech:name", {})
            await self._show(
                chat_id, None,
                "نام تکنولوژی را بنویس.\nبرای دسته‌بندی: «Python | زبان»",
                _kb([_buttons((("⬅️ تکنولوژی‌ها", "hub:adm:tc"),))]),
            )
            return
        if args[1:2] == ["del"] and len(args) > 2 and args[2].isdigit():
            service.delete_technology(int(args[2]), actor=f"owner:{user_id}")
            await self.show_tech_admin(chat_id, None)
            return
        await self.show_tech_admin(chat_id, message_id)

    async def _record_admin_callback(self, chat_id: Any, user_id: Any, message_id: Any,
                                     args: list[str]) -> None:
        service = self.service
        assert service is not None
        if args[1:2] == ["add"] and len(args) > 2:
            service.save_draft(user_id, f"admin:record:title:{args[2]}", {})
            await self._show(
                chat_id, None,
                "عنوان را بنویس.\nبرای جزئیات بیشتر: «عنوان | سازمان | دوره»",
                _kb([_buttons((("⬅️ سوابق", "hub:adm:rd"),))]),
            )
            return
        if args[1:2] == ["del"] and len(args) > 2 and args[2].isdigit():
            service.delete_record(int(args[2]), actor=f"owner:{user_id}")
            await self.show_record_admin(chat_id, None)
            return
        await self.show_record_admin(chat_id, message_id)

    async def _portfolio_admin_callback(self, chat_id: Any, user_id: Any,
                                        message_id: Any, args: list[str]) -> None:
        service = self.service
        assert service is not None
        if args[1:2] == ["new"]:
            service.save_draft(user_id, "admin:portfolio:new-title", {})
            await self._show(
                chat_id, None,
                "🖼 نام پروژهٔ جدید را بنویس.",
                _kb([_buttons((("⬅️ نمونه‌کارها", "hub:adm:pf"),))]),
            )
            return
        if len(args) < 2:
            await self.show_portfolio_admin(chat_id, message_id)
            return
        op = args[1]
        if op in {"e", "t", "d", "u", "w"} and len(args) > 2 and args[2].isdigit():
            item_id = int(args[2])
            if op == "e":
                await self.show_portfolio_editor(chat_id, item_id, message_id)
            elif op == "t":
                service.toggle_portfolio(item_id)
                await self.show_portfolio_editor(chat_id, item_id, message_id)
            elif op == "d":
                service.delete_portfolio(item_id)
                await self.show_portfolio_admin(chat_id, None)
            elif op in {"u", "w"}:
                service.move_portfolio(item_id, -1 if op == "u" else 1)
                await self.show_portfolio_admin(chat_id, None)
            return
        if op == "f" and len(args) > 3 and args[2].isdigit():
            field = args[3]
            item_id = int(args[2])
            if field not in PORTFOLIO_FIELDS:
                await self.show_portfolio_editor(chat_id, item_id, message_id)
                return
            step = (
                f"admin:portfolio:cover:{item_id}" if field == "cover"
                else f"admin:portfolio:{field}:{item_id}"
            )
            service.save_draft(user_id, step, {})
            label = PORTFOLIO_FIELDS[field]
            hint = (
                "تصویر کاور را بفرست." if field == "cover"
                else f"مقدار «{label}» را بنویس. برای خالی‌کردن: -"
            )
            await self._show(
                chat_id, None, f"✏️ {label}\n\n{hint}",
                _kb([_buttons((("⬅️ نمونه‌کار", f"hub:adm:pf:e:{item_id}"),))]),
            )
            return
        await self.show_portfolio_admin(chat_id, message_id)

    async def _product_admin_callback(self, chat_id: Any, user_id: Any,
                                      message_id: Any, args: list[str]) -> None:
        service = self.service
        assert service is not None
        if len(args) < 2:
            await self.show_product_admin(chat_id, message_id)
            return
        op = args[1]
        if op == "e" and len(args) > 2:
            await self.show_product_editor(chat_id, args[2], message_id)
            return
        if op == "f" and len(args) > 3:
            code, field = args[2], args[3]
            if field not in PRODUCT_FIELDS:
                await self.show_product_editor(chat_id, code, message_id)
                return
            step = (
                f"admin:product:image:{code}" if field == "image"
                else f"admin:product:{field}:{code}"
            )
            service.save_draft(user_id, step, {})
            label = PRODUCT_FIELDS[field]
            hint = (
                "تصویر محصول را بفرست." if field == "image"
                else f"مقدار «{label}» را بنویس. برای خالی‌کردن: -"
            )
            await self._show(
                chat_id, None, f"✏️ {label}\n\n{hint}",
                _kb([_buttons((("⬅️ محصول", f"hub:adm:pr:e:{code}"),))]),
            )
            return
        await self.show_product_admin(chat_id, message_id)

    async def _contact_admin_callback(self, chat_id: Any, user_id: Any,
                                      message_id: Any, args: list[str]) -> None:
        service = self.service
        assert service is not None
        if args[1:2] == ["add"] and len(args) > 2:
            service.save_draft(user_id, f"admin:contact:value:{args[2]}", {})
            label = CONTACT_KINDS.get(args[2], "مقدار")
            await self._show(
                chat_id, None,
                f"مقدار {label} را بنویس.\nبرای متن و لینک جدا: «متن | https://…»",
                _kb([_buttons((("⬅️ راه‌های ارتباط", "hub:adm:ct"),))]),
            )
            return
        if args[1:2] == ["del"] and len(args) > 2 and args[2].isdigit():
            service.delete_contact(int(args[2]))
            await self.show_contact_admin(chat_id, None)
            return
        await self.show_contact_admin(chat_id, message_id)

    async def _repo_admin_callback(self, chat_id: Any, user_id: Any,
                                   message_id: Any, args: list[str]) -> None:
        service = self.service
        assert service is not None
        if args[1:2] == ["add"]:
            service.save_draft(user_id, "admin:repo:name", {})
            await self._show(
                chat_id, None,
                "نام مخزن را بنویس.\nبرای افزودن لینک در همان پیام: «نام | https://github.com/…»",
                _kb([_buttons((("⬅️ مخازن", "hub:adm:rp"),))]),
            )
            return
        if args[1:2] == ["del"] and len(args) > 2 and args[2].isdigit():
            service.delete_repository(int(args[2]))
            await self.show_repo_admin(chat_id, None)
            return
        await self.show_repo_admin(chat_id, message_id)

    async def _admin_set_status(self, chat_id: Any, order_id: int, status: str) -> None:
        service = self.service
        assert service is not None
        try:
            order = service.set_status(order_id, status, actor="owner")
        except ValueError:
            order = None
        if order is None:
            await self._show(
                chat_id, None, "وضعیت ثبت نشد.",
                _kb([_buttons((("⬅️ سفارش‌ها", "hub:adm:od"),))]),
            )
            return
        note = f"وضعیت سفارش {order['code']} به «{order['status_label']}» تغییر کرد."
        await self._notify_customer(
            order["chat_id"],
            f"📦 سفارش {order['code']}\n{note}\n\n"
            + ("برای دیدن جزئیات «📋 سفارش‌های من» را بزن." if order["chat_id"] else ""),
        )
        await self.show_order_admin_detail(chat_id, order_id, None)

    # ----------------------------------------------------------------- text

    async def handle_text(self, chat_id: Any, user_id: Any, text: str,
                          message: dict[str, Any] | None = None) -> bool:
        """Consume the answer of an open flow. Returns True when handled."""
        service = self.service
        if service is None:
            return False
        service.clear_stale_draft(user_id)
        draft = service.draft(user_id)
        if not draft or not draft.get("step"):
            return False
        value = (text or "").strip()
        if value.startswith("/"):
            service.clear_draft(user_id)
            return False
        step = str(draft["step"])
        data = draft.get("data") or {}
        user = (message or {}).get("from") or {}

        if step.startswith("coop:"):
            await self._coop_text(chat_id, user_id, step, data, value, user)
            return True
        if step.startswith("order:"):
            await self._order_text(chat_id, user_id, step, data, value, user)
            return True
        if step.startswith("exam:"):
            await self._exam_text(chat_id, user_id, step, data, value, user)
            return True
        if step.startswith("admin:"):
            await self._admin_text(chat_id, user_id, step, value)
            return True
        if step == "contact:message":
            await self._contact_message(chat_id, user_id, value, user)
            return True
        return False

    async def _coop_text(self, chat_id: Any, user_id: Any, step: str,
                         data: dict[str, Any], value: str,
                         user: dict[str, Any] | None) -> None:
        service = self.service
        assert service is not None
        name = step.split(":", 1)[-1]
        if name == "body":
            if len(value) < 20:
                await self.bot.send(
                    chat_id, "پیشنهادت کوتاه است؛ کمی بیشتر توضیح بده (حداقل ۲۰ نویسه)."
                )
                return
            data["body"] = value[:3000]
            await self._coop_ask_contact(chat_id, user_id, data)
            return
        if name == "contact":
            data["contact_value"] = value[:300]
            await self._submit_cooperation(chat_id, user_id, user, data)
            return
        service.clear_draft(user_id)
        await self.show_cooperation(chat_id, user_id)

    async def _contact_message(self, chat_id: Any, user_id: Any, value: str,
                               user: dict[str, Any]) -> None:
        service = self.service
        assert service is not None
        service.clear_draft(user_id)
        full_name = " ".join(
            part for part in (user.get("first_name"), user.get("last_name")) if part
        ).strip()
        try:
            message = service.add_message(
                "contact", user_id, value, chat_id=chat_id,
                username=str(user.get("username") or ""), full_name=full_name,
            )
        except ValueError as exc:
            await self.bot.send(chat_id, f"ثبت نشد: {exc}")
            return
        await self._notify_owners(
            f"✉️ پیام تازه — {message['kind_label']}\n\n"
            f"از: {full_name or '—'}"
            + (f" / @{user.get('username')}" if user.get("username") else "")
            + f" (id {user_id})\n\n{_clip(value, 2500)}",
            _kb([_buttons((("📂 پاسخ در پنل", f"hub:adm:mv:{message['id']}"),))]),
        )
        await self._show(
            chat_id, None,
            "✅ پیامت رسید؛ در اولین فرصت پاسخ می‌دهم.",
            _kb([_buttons(BACK_ROW)]),
        )

    async def _write(self, chat_id: Any, action, *args: Any, **kwargs: Any) -> bool:
        """Run one catalog write; a rejected value is reported, not raised."""
        try:
            action(*args, **kwargs)
        except ValueError as exc:
            await self.bot.send(chat_id, f"ثبت نشد: {exc}")
            return False
        return True

    async def _admin_text(self, chat_id: Any, user_id: Any, step: str,
                          value: str) -> None:
        service = self.service
        assert service is not None
        parts = step.split(":")
        scope = parts[1] if len(parts) > 1 else ""
        if scope == "content" and len(parts) > 2:
            key = parts[2]
            if not await self._write(
                chat_id, service.set_content, key, value, actor=f"owner:{user_id}"
            ):
                return
            service.clear_draft(user_id)
            await self.show_content_admin(chat_id, None)
            return
        if scope == "broadcast":
            service.clear_draft(user_id)
            await self._run_broadcast(chat_id, value)
            return
        if scope == "reply" and len(parts) > 2 and parts[2].isdigit():
            message_id_value = int(parts[2])
            service.clear_draft(user_id)
            item = service.message(message_id_value)
            if item is not None and item["chat_id"]:
                await self._notify_customer(
                    item["chat_id"],
                    "✉️ پاسخ علی نظیری\n\n" + _clip(value, 3000),
                    _kb([_buttons(BACK_ROW)]),
                )
                service.set_message_status(message_id_value, "replied")
            await self.show_message_admin_detail(chat_id, message_id_value, None)
            return
        if scope == "quote" and len(parts) > 2 and parts[2].isdigit():
            order_id = int(parts[2])
            raw = _digits(value).replace("|", " ").split()
            amount = _amount(raw[0]) if raw else None
            days = None
            for chunk in raw[1:]:
                parsed = _amount(chunk)
                if parsed:
                    days = parsed
            service.clear_draft(user_id)
            if not amount:
                await self._show(
                    chat_id, None, "مبلغ معتبر نیست؛ دوباره تلاش کن.",
                    _kb([_buttons((("⬅️ سفارش", f"hub:adm:ov:{order_id}"),))]),
                )
                return
            order = service.set_quote(order_id, amount, days=days, actor="owner")
            if order is not None:
                await self._notify_customer(
                    order["chat_id"],
                    f"💰 پیشنهاد قیمت سفارش {order['code']}\n\n"
                    f"مبلغ: {money(order['quote_amount'])} تومان"
                    + (f"\nزمان تحویل: {order['quote_days']} روز" if order["quote_days"] else "")
                    + (f"\nتوضیح: {order['quote_note']}" if order["quote_note"] else "")
                    + "\n\nبرای تأیید یا پرسش، همین‌جا پیام بده.",
                )
            await self.show_order_admin_detail(chat_id, order_id, None)
            return
        if scope == "message" and len(parts) > 2 and parts[2].isdigit():
            order_id = int(parts[2])
            service.clear_draft(user_id)
            order = service.get_order(order_id)
            if order is not None:
                service.add_event(
                    order_id, "message", value, actor="owner", visible=True
                )
                await self._notify_customer(
                    order["chat_id"],
                    f"✉️ پیام دربارهٔ سفارش {order['code']}\n\n{_clip(value, 3000)}",
                )
            await self.show_order_admin_detail(chat_id, order_id, None)
            return
        if scope == "skill" and parts[2:3] == ["name"] and len(parts) > 3:
            service.clear_draft(user_id)
            await self._write(
                chat_id, service.add_skill, value, parts[3], actor=f"owner:{user_id}"
            )
            await self.show_skill_admin(chat_id, None)
            return
        if scope == "tech":
            service.clear_draft(user_id)
            name, _, group = value.partition("|")
            await self._write(
                chat_id, service.add_technology,
                name, (group or "سایر").strip(), actor=f"owner:{user_id}",
            )
            await self.show_tech_admin(chat_id, None)
            return
        if scope == "record" and len(parts) > 3:
            service.clear_draft(user_id)
            title, _, detail = value.partition("|")
            organization, _, period = detail.partition("|")
            await self._write(
                chat_id, service.add_record, title, kind=parts[3],
                organization=organization.strip(), period=period.strip(),
                actor=f"owner:{user_id}",
            )
            await self.show_record_admin(chat_id, None)
            return
        if scope == "contact" and len(parts) > 3:
            service.clear_draft(user_id)
            text_value, _, url = value.partition("|")
            await self._write(
                chat_id, service.add_contact, parts[3], text_value.strip(),
                url=url.strip(), actor=f"owner:{user_id}",
            )
            await self.show_contact_admin(chat_id, None)
            return
        if scope == "repo":
            service.clear_draft(user_id)
            if parts[2:3] == ["name"]:
                name, _, url = value.partition("|")
                await self._write(
                    chat_id, service.add_repository, name.strip(), url.strip()
                )
            await self.show_repo_admin(chat_id, None)
            return
        if scope == "portfolio" and len(parts) > 2:
            field = parts[2]
            if field == "new-title":
                service.clear_draft(user_id)
                try:
                    item = service.add_portfolio(value)
                except ValueError as exc:
                    await self.bot.send(chat_id, f"ثبت نشد: {exc}")
                    await self.show_portfolio_admin(chat_id, None)
                    return
                await self.show_portfolio_editor(chat_id, int(item["id"]), None)
                return
            if field in PORTFOLIO_FIELDS and field != "cover" and len(parts) > 3 and parts[3].isdigit():
                service.clear_draft(user_id)
                service.update_portfolio(
                    int(parts[3]), **{field: "" if value == "-" else value}
                )
                await self.show_portfolio_editor(chat_id, int(parts[3]), None)
                return
        if scope == "product" and len(parts) > 3:
            field, code = parts[2], parts[3]
            service.clear_draft(user_id)
            if field in PRODUCT_FIELDS:
                service.update_product(code, **{field: "" if value == "-" else value})
            await self.show_product_editor(chat_id, code, None)
            return
        service.clear_draft(user_id)
        await self.show_admin(chat_id, None)

    async def handle_photo(self, chat_id: Any, user_id: Any,
                           message: dict[str, Any]) -> bool:
        """A picture sent inside a flow: portfolio cover, product image, attachment."""
        service = self.service
        if service is None:
            return False
        draft = service.draft(user_id)
        if not draft or not draft.get("step"):
            return False
        step = str(draft["step"])
        file_id, unique_id, name = self._photo_payload(message)
        if not file_id:
            return False
        if step.startswith("admin:file:") and step.rsplit(":", 1)[-1].isdigit():
            order_id = int(step.rsplit(":", 1)[-1])
            service.clear_draft(user_id)
            order = service.get_order(order_id)
            if order is not None and order["chat_id"]:
                await self.bot.send_document(
                    order["chat_id"], file_id,
                    caption=f"📎 فایل سفارش {order['code']}",
                )
                service.add_event(
                    order_id, "file", f"فایل ارسال‌شده به مشتری: {name}",
                    actor="owner", visible=True,
                )
            await self.show_order_admin_detail(chat_id, order_id, None)
            return True
        if step == EXAM_PAY_STEP:
            await self._exam_receipt(chat_id, user_id, draft, file_id, message)
            return True
        if step == "order:attachments":
            data = draft.get("data") or {}
            attachments = list(data.get("attachments") or [])
            if len(attachments) >= 10:
                await self.bot.send(chat_id, "حداکثر ۱۰ فایل ثبت می‌شود.")
                return True
            attachments.append({
                "file_id": file_id,
                "unique_id": unique_id,
                "name": name,
            })
            data["attachments"] = attachments
            service.save_draft(user_id, "order:attachments", data)
            await self._show(
                chat_id, None,
                f"✅ فایل ثبت شد ({len(attachments)} از ۱۰).\n"
                "فایل دیگری بفرست یا ادامه بده.",
                _kb([_buttons((("ادامه ➡️", "hub:o:next-contact"),))]),
            )
            return True
        if step.startswith("admin:portfolio:cover:") and step.rsplit(":", 1)[-1].isdigit():
            item_id = int(step.rsplit(":", 1)[-1])
            service.clear_draft(user_id)
            service.update_portfolio(item_id, cover_file_id=file_id)
            await self.show_portfolio_editor(chat_id, item_id, None)
            return True
        if step.startswith("admin:product:image:"):
            code = step.rsplit(":", 1)[-1]
            service.clear_draft(user_id)
            service.update_product(code, image_file_id=file_id)
            await self.show_product_editor(chat_id, code, None)
            return True
        return False

    @staticmethod
    def _photo_payload(message: dict[str, Any]) -> tuple[str, str, str]:
        """(file_id, file_unique_id, name) for a picture or any document."""
        photos = message.get("photo") or []
        if photos:
            best = photos[-1] or {}
            return (
                str(best.get("file_id") or ""),
                str(best.get("file_unique_id") or ""),
                "تصویر",
            )
        document = message.get("document") or {}
        if document.get("file_id"):
            return (
                str(document.get("file_id") or ""),
                str(document.get("file_unique_id") or ""),
                str(document.get("file_name") or "فایل")[:120],
            )
        return "", "", ""


__all__ = ["HubUI", "CONTENT_LABELS", "ORDER_STEPS"]
