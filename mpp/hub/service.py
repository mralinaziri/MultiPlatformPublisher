"""Data access + business rules for the personal hub.

Nothing in this module talks to Telegram and nothing in it touches the
forwarder's sources, destinations, deliveries or customer credits. The bot UI
(:mod:`mpp.hub.ui`) renders what these methods return and sends the notices.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func

from ..database.clock import utcnow
from .models import (
    HubContactLink,
    HubContent,
    HubDiscount,
    HubDraft,
    HubMessage,
    HubOrder,
    HubOrderEvent,
    HubPortfolio,
    HubProduct,
    HubRecord,
    HubRepository,
    HubSkill,
    HubTechnology,
    HubUsage,
    HubUser,
)

log = logging.getLogger(__name__)

# --------------------------------------------------------------- taxonomy

ORDER_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("website", "طراحی وب‌سایت"),
    ("shop", "طراحی فروشگاه اینترنتی"),
    ("webapp", "توسعه وب‌اپلیکیشن"),
    ("desktop", "برنامه‌نویسی نرم‌افزار دسکتاپ"),
    ("bot", "توسعه ربات تلگرام"),
    ("automation", "سیستم‌های اتوماسیون"),
    ("ai", "هوش مصنوعی و یکپارچه‌سازی AI"),
    ("api", "طراحی و توسعه API"),
    ("custom", "توسعه سیستم‌های اختصاصی"),
    ("consulting", "مشاوره فنی و معماری نرم‌افزار"),
    ("other", "سایر پروژه‌ها"),
)

# The ordered state machine the owner asked for. ``label`` is what the
# customer and the owner both read; ``open`` marks a still-running order.
ORDER_STATUSES: dict[str, str] = {
    "submitted": "ثبت‌شده",
    "reviewing": "در حال بررسی",
    "need_info": "نیازمند اطلاعات بیشتر",
    "priced": "قیمت‌گذاری‌شده",
    "quoted": "پیشنهاد ارسال‌شده",
    "accepted": "تأیید مشتری",
    "in_progress": "در حال اجرا",
    "done": "تکمیل‌شده",
    "rejected": "ردشده",
    "cancelled": "لغوشده",
}

ORDER_STATUS_ORDER: tuple[str, ...] = tuple(ORDER_STATUSES)

BUDGET_TYPES: dict[str, str] = {
    "fixed": "مبلغ مقطوع",
    "range": "بازهٔ بودجه",
    "negotiable": "توافقی",
}

CURRENCIES: dict[str, str] = {
    "IRR": "تومان",
    "USD": "دلار",
    "EUR": "یورو",
}

URGENCIES: dict[str, str] = {
    "normal": "عادی",
    "urgent": "فوری",
    "critical": "خیلی فوری",
}

CONTACT_PREFS: dict[str, str] = {
    "telegram": "همین چت تلگرام",
    "email": "ایمیل",
    "phone": "تلفن",
}

# The models of cooperation a visitor can ask for. One tap, no typing.
COOPERATION_KINDS: dict[str, str] = {
    "project": "همکاری در پروژه",
    "fulltime": "همکاری تمام‌وقت",
    "parttime": "همکاری پاره‌وقت",
    "outsourcing": "برون‌سپاری بخشی از کار",
    "marketing": "بازاریابی و فروش",
    "other": "سایر پیشنهادها",
}

# What a "ارتباط با من" note and a "همکاری" request are, in one inbox.
MESSAGE_KINDS: dict[str, str] = {
    "contact": "پیام ارتباط با من",
    "cooperation": "درخواست همکاری",
    "exam_receipt": "رسید شارژ امتحان یار",
    "exam_apk": "درخواست APK امتحان یار",
}

MESSAGE_STATUSES: dict[str, str] = {
    "new": "جدید",
    "read": "بررسی‌شده",
    "replied": "پاسخ داده‌شده",
}

SKILL_CATEGORIES: dict[str, str] = {
    "frontend": "توسعهٔ فرانت‌اند",
    "backend": "توسعهٔ بک‌اند",
    "fullstack": "توسعهٔ فول‌استک",
    "desktop": "نرم‌افزار دسکتاپ",
    "database": "پایگاه داده",
    "api": "یکپارچه‌سازی API",
    "automation": "اتوماسیون",
    "ai": "هوش مصنوعی",
    "uiux": "طراحی رابط و تجربهٔ کاربری",
    "architecture": "معماری نرم‌افزار",
    "other": "سایر مهارت‌ها",
}

CONTACT_KINDS: dict[str, str] = {
    "telegram": "تلگرام",
    "email": "ایمیل",
    "website": "وب‌سایت",
    "github": "GitHub",
    "social": "شبکهٔ اجتماعی",
    "phone": "تلفن",
    "other": "سایر",
}

RECORD_KINDS: dict[str, str] = {
    "education": "تحصیلات",
    "experience": "سابقهٔ کاری",
    "achievement": "دستاورد",
}


# --------------------------------------------------------------- default text
# Everything here is only a starting value: the owner rewrites each one from
# the bot's admin menu (``/hub`` → محتوا). No fabricated skill, project,
# employer, degree or contact detail is seeded anywhere.
# The greeting of /start, in the owner's own words: a few short lines so it
# is read in one glance, ending on the menu prompt (the six buttons carry the
# rest).
WELCOME_TEXT = (
    "سلام! 👋\n"
    "خوشحالم که اینجایی.\n\n"
    "من علی نظیری‌ام؛ ایده‌ها و نیازهای دیجیتال رو به وب‌سایت، "
    "نرم‌افزار و سیستم‌های اتوماسیون تبدیل می‌کنم.\n\n"
    "از منوی زیر می‌تونی رزومه و نمونه‌کارهام رو ببینی، پروژه ثبت کنی "
    "یا با من در ارتباط باشی.\n\n"
    "👇 یکی از گزینه‌های زیر رو انتخاب کن."
)

# Greetings seeded before this one. A stored copy of these is upgraded once,
# while a greeting the owner wrote themselves is never touched.
LEGACY_WELCOME_TEXTS: tuple[str, ...] = (
    "سلام! 👋\n"
    "خوشحالم که اینجایی.\n\n"
    "من در دنیای برنامه‌نویسی و توسعه محصولات دیجیتال فعالیت می‌کنم. تلاشم "
    "اینه که ایده‌ها و نیازها رو به راهکارهایی کاربردی تبدیل کنم؛ از ساخت یک "
    "وب‌سایت گرفته تا توسعه نرم‌افزار و خودکارسازی فرایندها.\n\n"
    "💼 تخصص‌ها و زمینه‌های فعالیت من:\n\n"
    "🌐 طراحی و توسعه وب‌سایت\n"
    "ساخت وب‌سایت متناسب با هدف و نیاز هر پروژه\n\n"
    "💻 برنامه‌نویسی و نرم‌افزار اختصاصی\n"
    "توسعه ابزارها و قابلیت‌هایی برای نیازهای خاص\n\n"
    "⚙️ سیستم‌های اتوماسیون\n"
    "ساده‌تر کردن فرایندها و کاهش کارهای تکراری\n\n"
    "🧩 توسعه راهکارهای دیجیتال\n"
    "کمک به تبدیل ایده‌ها به پروژه‌های قابل اجرا\n\n"
    "🚀 از طریق این ربات می‌تونی:\n\n"
    "👤 رزومه من: با مهارت‌ها و نمونه‌کارهام بیشتر آشنا بشی\n"
    "💼 ثبت سفارش پروژه: ایده یا درخواست پروژه‌ات رو ثبت کنی\n"
    "🐙 GitHub من: پروژه‌ها و کدهای من رو ببینی\n"
    "✈️ سامانه فورواردر: به سامانه دسترسی داشته باشی\n"
    "🏷️ تخفیفان: به بخش تخفیفان سر بزنی\n"
    "💬 ارتباط با من: برای همکاری یا پرسیدن سؤال‌هات پیام بدی\n\n"
    "💡 ایده‌ای توی ذهنته؟\n"
    "خوشحال می‌شم درباره‌اش با هم صحبت کنیم.\n\n"
    "👇 برای شروع، یکی از گزینه‌های زیر رو انتخاب کن.",
    "سلام! 👋\n\n"
    "به مرکز خدمات و پروژه‌های دیجیتال من خوش آمدید.\n\n"
    "من در زمینه طراحی و توسعه وب‌سایت، برنامه‌نویسی، ساخت نرم‌افزارهای "
    "اختصاصی و سیستم‌های اتوماسیون فعالیت می‌کنم.\n\n"
    "از طریق این ربات می‌توانید با تخصص‌ها و نمونه‌کارهای من آشنا شوید، "
    "پروژه خود را ثبت کنید و به محصولات دیجیتال من دسترسی داشته باشید.",
)

CONTENT_DEFAULTS: dict[str, str] = {
    "brand_name": "",
    "welcome_text": WELCOME_TEXT,
    "resume_intro": (
        "از ایده تا تحویل: وب‌سایت، نرم‌افزار اختصاصی و اتوماسیون را طوری "
        "می‌سازم که کار را واقعاً ساده‌تر کند.\n"
        "کاری که تحویل می‌گیری، فردا هم کار می‌کند."
    ),
    "resume_focus": (
        "وب و نرم‌افزار اختصاصی؛ اتوماسیون برای حذف کارهای تکراری."
    ),
    "resume_approach": (
        "اول نیاز را دقیق می‌فهمم، بعد مسیر و معماری را روشن می‌کنم و "
        "مرحله‌به‌مرحله تحویل می‌دهم؛ بدون سردرگمی و بدون غافلگیری."
    ),
    "resume_goals": (
        "محصولی می‌سازم که بعد از تحویل هم پایدار بماند و همکاری ادامه "
        "پیدا کند، نه یک پروژهٔ یک‌بارمصرف."
    ),
    "about_tagline": "علی نظیری — برنامه‌نویس و سازندهٔ محصولات نرم‌افزاری",
    "cooperation_intro": (
        "همیشه برای همکاری با افراد و تیم‌هایی که مسئلهٔ واقعی دارند باز هستم. "
        "اگر پیشنهادی داری، در چند خط برایم بنویس تا بررسی کنم."
    ),
    "cooperation_offers": (
        "• همکاری در پروژه‌های وب و نرم‌افزار\n"
        "• همکاری تمام‌وقت یا پاره‌وقت در تیم محصول\n"
        "• برون‌سپاری بخشی از کار (طراحی، توسعه، اتوماسیون)\n"
        "• بازاریابی و فروش محصولات نرم‌افزاری"
    ),
    "cooperation_ack_note": "درخواستت ثبت شد؛ اگر مناسب بود خودم پیام می‌دهم.",
    "skills_note": "",
    "portfolio_note": "",
    "education_note": "",
    "forwarder_intro": (
        "سامانهٔ فورواردر، محصول عملیاتی من برای انتشار خودکار محتوا است: "
        "پیام کانال مبدأ را می‌گیرد و در گروه‌ها و مقصدهای انتخاب‌شده منتشر می‌کند."
    ),
    "github_username": "",
    "github_note": (
        "اگر پروژه‌ها به کارت آمد، با ستاره دادن به مخزن‌ها حمایت کن ⭐"
    ),
    "contact_note": "برای همکاری یا سفارش پروژه، از تلگرام یا تلفن پیام بده.",
    "order_intro": (
        "در چند مرحله کوتاه، پروژه‌تان را ثبت کنید. هر مرحله را می‌توانید "
        "با دکمهٔ «لغو» رها کنید و بعداً ادامه دهید."
    ),
    "order_ack_note": "بعد از ثبت، وضعیت سفارش را از همین ربات می‌بینید.",
    "takhfifan_feed_url": "",
    # The exam helper is an outside system: the owner stores its address
    # (@username or a full URL) and the menu turns it into a link button.
    "exam_url": "",
    "exam_note": "",
}

PRODUCT_DEFAULTS: tuple[dict[str, Any], ...] = (
    {
        "code": "forwarder",
        "name": "سامانه فورواردر",
        "tagline": "انتشار خودکار محتوا در گروه‌ها و شبکه‌های اجتماعی",
        "description": (
            "فورواردر پیام‌های کانال مبدأ را جمع می‌کند و در مقصدهای "
            "انتخاب‌شده منتشر می‌کند؛ با صف، تلاش مجدد، محدودیت نرخ و "
            "گزارش تحویل."
        ),
        "features": (
            "• انتشار در گروه‌ها و کانال‌های متعدد\n"
            "• صف تحویل با تلاش مجدد و گزارش خطا\n"
            "• اعتبار و سهمیهٔ روزانه برای هر مشتری\n"
            "• پلن‌های اشتراک و پرداخت کارت‌به‌کارت"
        ),
        "status": "فعال",
    },
    {
        "code": "takhfifan",
        "name": "تخفیفان | تخفیف‌های دیجی‌کالا",
        "tagline": "تخفیف‌هایی که ناظر دیجی‌کالا پیدا می‌کند",
        "description": (
            "تخفیفان معرفی محصول نیست: ناظر دیجی‌کالا قیمت‌ها را رصد "
            "می‌کند، هر کاهش قیمتی را پیدا می‌کند و ربات آن تخفیف‌ها را "
            "برای کسانی که اعلان تخفیف را روشن کرده‌اند می‌فرستد."
        ),
        "features": (
            "• خواندن فید تخفیف‌های ناظر دیجی‌کالا\n"
            "• ارسال هر تخفیف تازه فقط یک‌بار\n"
            "• کلید اعلان جدا در همین بخش\n"
            "• ارسال فقط از لحظهٔ روشن‌کردن اعلان"
        ),
        "status": "فعال",
    },
)


_EXAM_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{4,31}$")


def check_exam_url(value: Any) -> str:
    """Accept only an address the menu can turn into a real link button.

    Empty is allowed (the screen then explains that no link is set). A full
    http(s) URL, ``t.me/<name>`` and a bare ``@username`` are all accepted;
    anything else is refused so the owner never saves a dead link.
    """
    raw = str(value or "").strip()
    if not raw:
        return ""
    candidate = "https://" + raw if raw.lower().startswith("t.me/") else raw
    if candidate.lower().startswith(("http://", "https://")):
        parts = urllib.parse.urlsplit(candidate)
        if parts.netloc and not any(ch.isspace() for ch in candidate):
            return raw
        raise ValueError(
            "لینک امتحان یار معتبر نیست؛ یک آدرس https:// یا @username بفرست."
        )
    if _EXAM_USERNAME_RE.match(raw.lstrip("@").strip()):
        return raw
    raise ValueError(
        "لینک امتحان یار معتبر نیست؛ یک آدرس https:// یا @username بفرست."
    )


def money(value: int | None) -> str:
    """A grouped number, or a dash for an unset amount."""
    return f"{int(value):,}" if value else "—"


def _tid(value: Any) -> str:
    """A Telegram id as a bare string, empty when nothing was given."""
    return str(value or "").strip()


def _optional_amount(value: Any) -> int | None:
    """A non-negative whole number, or None when the feed left it out."""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


class HubService:
    """All reads and writes of the hub, independent from the bot transport."""

    def __init__(self, db, config=None) -> None:
        self.db = db
        self.config = config

    def _delete(self, model, record_id: int) -> bool:
        """Delete one catalog row by id; False when it is already gone."""
        with self.db.session() as session:
            row = session.get(model, int(record_id))
            if row is None:
                return False
            session.delete(row)
            session.commit()
            return True

    # ------------------------------------------------------------- content

    def ensure_defaults(self) -> None:
        """Seed the editable texts and the two products; upgrade an old seed."""
        with self.db.session() as session:
            existing = {row.key for row in session.query(HubContent.key).all()}
            for key, value in CONTENT_DEFAULTS.items():
                if key not in existing:
                    session.add(HubContent(key=key, value=value))
            # The greeting ships in the code, so a database that still holds
            # the previous seed is moved to the new one; a text the owner
            # rewrote is left exactly as it is.
            stored = session.get(HubContent, "welcome_text")
            if stored is not None and (stored.value or "") in LEGACY_WELCOME_TEXTS:
                stored.value = CONTENT_DEFAULTS["welcome_text"]
                stored.updated_at = utcnow()
            # Older databases seeded these notes empty; fill only a blank one
            # so a note the owner wrote is never replaced.
            for key in ("github_note", "contact_note"):
                row = session.get(HubContent, key)
                if row is not None and not (row.value or "").strip():
                    row.value = CONTENT_DEFAULTS[key]
                    row.updated_at = utcnow()
            codes = {row.code for row in session.query(HubProduct.code).all()}
            for position, item in enumerate(PRODUCT_DEFAULTS):
                if item["code"] in codes:
                    continue
                session.add(
                    HubProduct(
                        code=item["code"],
                        name=item["name"],
                        tagline=item["tagline"],
                        description=item["description"],
                        features=item["features"],
                        status=item["status"],
                        position=position,
                    )
                )
            session.commit()

    def content(self) -> dict[str, str]:
        with self.db.session() as session:
            rows = session.query(HubContent).all()
            stored = {row.key: row.value or "" for row in rows}
        return {**CONTENT_DEFAULTS, **stored}

    def get(self, key: str) -> str:
        return self.content().get(key, "")

    def set_content(self, key: str, value: str, *, actor: str = "owner") -> None:
        if key not in CONTENT_DEFAULTS:
            raise ValueError("این کلید محتوا شناخته نشده است")
        if key == "exam_url":
            value = check_exam_url(value)
        with self.db.session() as session:
            row = session.get(HubContent, key)
            if row is None:
                session.add(HubContent(key=key, value=value))
            else:
                row.value = value
                row.updated_at = utcnow()
            session.commit()
        log.info("hub content %s updated by %s", key, actor)

    # ------------------------------------------------------- resume catalog

    def list_skills(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(HubSkill)
            if active_only:
                query = query.filter(HubSkill.active.is_(True))
            rows = query.order_by(HubSkill.category, HubSkill.position, HubSkill.id).all()
            return [self._skill_row(row) for row in rows]

    @staticmethod
    def _skill_row(row: HubSkill) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "category": row.category,
            "category_label": SKILL_CATEGORIES.get(row.category, row.category),
            "name": row.name,
            "note": row.note or "",
            "position": int(row.position or 0),
            "active": bool(row.active),
        }

    def add_skill(self, name: str, category: str = "other",
                  note: str = "", *, actor: str = "owner") -> dict[str, Any]:
        name = (name or "").strip()
        if not name:
            raise ValueError("نام مهارت خالی است")
        category = category if category in SKILL_CATEGORIES else "other"
        with self.db.session() as session:
            highest = (
                session.query(func.max(HubSkill.position))
                .filter(HubSkill.category == category)
                .scalar()
            )
            row = HubSkill(
                name=name[:160], category=category, note=(note or "")[:300],
                position=int(highest or 0) + 1,
            )
            session.add(row)
            session.commit()
            return self._skill_row(row)

    def delete_skill(self, skill_id: int, *, actor: str = "owner") -> bool:
        return self._delete(HubSkill, skill_id)

    def list_technologies(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(HubTechnology)
            if active_only:
                query = query.filter(HubTechnology.active.is_(True))
            rows = query.order_by(HubTechnology.group, HubTechnology.position).all()
            return [
                {
                    "id": int(row.id),
                    "group": row.group,
                    "name": row.name,
                    "position": int(row.position or 0),
                    "active": bool(row.active),
                }
                for row in rows
            ]

    def add_technology(self, name: str, group: str = "سایر", *,
                       actor: str = "owner") -> dict[str, Any]:
        name = (name or "").strip()
        if not name:
            raise ValueError("نام تکنولوژی خالی است")
        with self.db.session() as session:
            row = HubTechnology(name=name[:160], group=(group or "سایر")[:64])
            session.add(row)
            session.commit()
            return {"id": int(row.id), "name": row.name, "group": row.group}

    def delete_technology(self, tech_id: int, *, actor: str = "owner") -> bool:
        return self._delete(HubTechnology, tech_id)

    def list_records(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(HubRecord)
            if active_only:
                query = query.filter(HubRecord.active.is_(True))
            rows = query.order_by(HubRecord.kind, HubRecord.position, HubRecord.id).all()
            return [
                {
                    "id": int(row.id),
                    "kind": row.kind,
                    "kind_label": RECORD_KINDS.get(row.kind, row.kind),
                    "title": row.title,
                    "organization": row.organization or "",
                    "period": row.period or "",
                    "description": row.description or "",
                    "active": bool(row.active),
                }
                for row in rows
            ]

    def add_record(self, title: str, *, kind: str = "education",
                   organization: str = "", period: str = "", description: str = "",
                   actor: str = "owner") -> dict[str, Any]:
        title = (title or "").strip()
        if not title:
            raise ValueError("عنوان خالی است")
        kind = kind if kind in RECORD_KINDS else "education"
        with self.db.session() as session:
            row = HubRecord(
                kind=kind, title=title[:200], organization=(organization or "")[:200],
                period=(period or "")[:80], description=description or "",
            )
            session.add(row)
            session.commit()
            return {"id": int(row.id), "title": row.title, "kind": kind}

    def delete_record(self, record_id: int, *, actor: str = "owner") -> bool:
        return self._delete(HubRecord, record_id)

    # ------------------------------------------------------------ portfolio

    def list_portfolio(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(HubPortfolio)
            if active_only:
                query = query.filter(HubPortfolio.active.is_(True))
            rows = query.order_by(HubPortfolio.position, HubPortfolio.id).all()
            return [self._portfolio_row(row) for row in rows]

    @staticmethod
    def _portfolio_row(row: HubPortfolio) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "title": row.title,
            "summary": row.summary or "",
            "problem": row.problem or "",
            "features": row.features or "",
            "technologies": row.technologies or "",
            "demo_url": row.demo_url or "",
            "github_url": row.github_url or "",
            "status": row.status or "",
            "cover_file_id": row.cover_file_id or "",
            "position": int(row.position or 0),
            "active": bool(row.active),
        }

    def get_portfolio(self, item_id: int) -> dict[str, Any] | None:
        with self.db.session() as session:
            row = session.get(HubPortfolio, int(item_id))
            return self._portfolio_row(row) if row is not None else None

    def add_portfolio(self, title: str, **fields: Any) -> dict[str, Any]:
        title = (title or "").strip()
        if not title:
            raise ValueError("نام پروژه خالی است")
        with self.db.session() as session:
            highest = session.query(func.max(HubPortfolio.position)).scalar()
            row = HubPortfolio(
                title=title[:200],
                summary=str(fields.get("summary") or ""),
                problem=str(fields.get("problem") or ""),
                features=str(fields.get("features") or ""),
                technologies=str(fields.get("technologies") or "")[:400],
                demo_url=str(fields.get("demo_url") or "")[:500],
                github_url=str(fields.get("github_url") or "")[:500],
                status=str(fields.get("status") or "تکمیل‌شده")[:40],
                position=int(highest or 0) + 1,
            )
            session.add(row)
            session.commit()
            return self._portfolio_row(row)

    def update_portfolio(self, item_id: int, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "title", "summary", "problem", "features", "technologies",
            "demo_url", "github_url", "status", "cover_file_id",
        }
        with self.db.session() as session:
            row = session.get(HubPortfolio, int(item_id))
            if row is None:
                return None
            for key, value in fields.items():
                if key not in allowed:
                    continue
                if key == "title" and not str(value or "").strip():
                    continue
                setattr(row, key, str(value or ""))
            row.updated_at = utcnow()
            session.commit()
            return self._portfolio_row(row)

    def delete_portfolio(self, item_id: int) -> bool:
        return self._delete(HubPortfolio, item_id)

    def toggle_portfolio(self, item_id: int) -> bool | None:
        with self.db.session() as session:
            row = session.get(HubPortfolio, int(item_id))
            if row is None:
                return None
            row.active = not bool(row.active)
            session.commit()
            return bool(row.active)

    def move_portfolio(self, item_id: int, delta: int) -> bool:
        """Swap positions with the neighbour in that direction (owner ordering)."""
        with self.db.session() as session:
            rows = (
                session.query(HubPortfolio)
                .order_by(HubPortfolio.position, HubPortfolio.id)
                .all()
            )
            index = next((i for i, row in enumerate(rows) if int(row.id) == int(item_id)), None)
            if index is None:
                return False
            target = index + (1 if delta > 0 else -1)
            if target < 0 or target >= len(rows):
                return False
            rows[index].position, rows[target].position = (
                rows[target].position, rows[index].position,
            )
            # Positions may be equal on legacy rows: renumber the whole list.
            for position, row in enumerate(rows):
                row.position = position
            session.commit()
            return True

    # ------------------------------------------------------------- products

    def list_products(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(HubProduct)
            if active_only:
                query = query.filter(HubProduct.active.is_(True))
            rows = query.order_by(HubProduct.position, HubProduct.id).all()
            return [self._product_row(row) for row in rows]

    @staticmethod
    def _product_row(row: HubProduct) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "code": row.code,
            "name": row.name,
            "tagline": row.tagline or "",
            "description": row.description or "",
            "features": row.features or "",
            "technologies": row.technologies or "",
            "status": row.status or "",
            "demo_url": row.demo_url or "",
            "github_url": row.github_url or "",
            "image_file_id": row.image_file_id or "",
            "active": bool(row.active),
        }

    def get_product(self, code: str) -> dict[str, Any] | None:
        with self.db.session() as session:
            row = session.query(HubProduct).filter(HubProduct.code == code).first()
            return self._product_row(row) if row is not None else None

    def update_product(self, code: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "name", "tagline", "description", "features", "technologies",
            "status", "demo_url", "github_url", "image_file_id",
        }
        with self.db.session() as session:
            row = session.query(HubProduct).filter(HubProduct.code == code).first()
            if row is None:
                return None
            for key, value in fields.items():
                if key in allowed:
                    setattr(row, key, str(value or ""))
            row.updated_at = utcnow()
            session.commit()
            return self._product_row(row)

    # ------------------------------------------------------------- contacts

    def list_contacts(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(HubContactLink)
            if active_only:
                query = query.filter(HubContactLink.active.is_(True))
            rows = query.order_by(HubContactLink.position, HubContactLink.id).all()
            return [
                {
                    "id": int(row.id),
                    "kind": row.kind,
                    "kind_label": CONTACT_KINDS.get(row.kind, row.kind),
                    "label": row.label or "",
                    "value": row.value or "",
                    "url": row.url or "",
                    "position": int(row.position or 0),
                    "active": bool(row.active),
                }
                for row in rows
            ]

    def add_contact(self, kind: str, value: str, *, label: str = "",
                    url: str = "", actor: str = "owner") -> dict[str, Any]:
        value = (value or "").strip()
        if not value:
            raise ValueError("مقدار راه ارتباطی خالی است")
        kind = kind if kind in CONTACT_KINDS else "other"
        with self.db.session() as session:
            highest = session.query(func.max(HubContactLink.position)).scalar()
            row = HubContactLink(
                kind=kind, label=(label or CONTACT_KINDS.get(kind, ""))[:120],
                value=value[:400], url=(url or "")[:500],
                position=int(highest or 0) + 1,
            )
            session.add(row)
            session.commit()
            return {"id": int(row.id), "kind": kind, "value": row.value}

    def delete_contact(self, contact_id: int) -> bool:
        return self._delete(HubContactLink, contact_id)

    # ----------------------------------------------------------- github

    def list_repositories(self, *, active_only: bool = True) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(HubRepository)
            if active_only:
                query = query.filter(HubRepository.active.is_(True))
            rows = query.order_by(HubRepository.position, HubRepository.id).all()
            return [
                {
                    "id": int(row.id),
                    "name": row.name,
                    "description": row.description or "",
                    "url": row.url or "",
                    "languages": row.languages or "",
                    "stars": int(row.stars or 0),
                    "source": row.source,
                }
                for row in rows
            ]

    def add_repository(self, name: str, url: str, *, description: str = "",
                       languages: str = "", stars: int = 0,
                       source: str = "manual") -> dict[str, Any]:
        name = (name or "").strip()
        if not name:
            raise ValueError("نام مخزن خالی است")
        with self.db.session() as session:
            existing = (
                session.query(HubRepository).filter(HubRepository.url == (url or "")).first()
            )
            if existing is not None:
                existing.name = name[:200]
                existing.description = description or ""
                existing.languages = (languages or "")[:300]
                existing.stars = int(stars or 0)
                existing.source = source
                session.commit()
                return {"id": int(existing.id), "name": existing.name}
            highest = session.query(func.max(HubRepository.position)).scalar()
            row = HubRepository(
                name=name[:200], description=description or "", url=(url or "")[:500],
                languages=(languages or "")[:300], stars=int(stars or 0),
                source=source, position=int(highest or 0) + 1,
            )
            session.add(row)
            session.commit()
            return {"id": int(row.id), "name": row.name}

    def delete_repository(self, repo_id: int) -> bool:
        return self._delete(HubRepository, repo_id)

    def fetch_repositories(self, username: str, token: str = "",
                           *, limit: int = 8, timeout: float = 8.0) -> list[dict[str, Any]]:
        """Read public repositories from the GitHub API (best effort only).

        A missing network, a rate limit or an odd response is returned as an
        empty list by the caller: the hand-registered repositories stay shown,
        so the screen never depends on the API being reachable.
        """
        username = (username or "").strip().lstrip("@")
        if not username:
            return []
        url = (
            f"https://api.github.com/users/{urllib.parse.quote(username)}/repos"
            f"?sort=updated&per_page={int(limit)}"
        )
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "personal-digital-hub",
                **({"Authorization": f"Bearer {token}"} if token else {}),
            },
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, list):
            return []
        return [
            {
                "name": str(item.get("name") or ""),
                "description": str(item.get("description") or ""),
                "url": str(item.get("html_url") or ""),
                "languages": str(item.get("language") or ""),
                "stars": int(item.get("stargazers_count") or 0),
            }
            for item in payload
            if isinstance(item, dict) and item.get("html_url")
        ]

    # ---------------------------------------------------------------- users

    def touch_user(self, telegram_user_id: Any, *, username: str = "",
                   full_name: str = "") -> dict[str, Any]:
        value = _tid(telegram_user_id)
        if not value.isdigit():
            raise ValueError("شناسهٔ عددی تلگرام لازم است")
        with self.db.session() as session:
            row = (
                session.query(HubUser)
                .filter(HubUser.telegram_user_id == value)
                .first()
            )
            if row is None:
                row = HubUser(
                    telegram_user_id=value, username=(username or "")[:128],
                    full_name=(full_name or "")[:256],
                )
                session.add(row)
            else:
                if username:
                    row.username = username[:128]
                if full_name and not (row.full_name or "").strip():
                    row.full_name = full_name[:256]
                row.last_seen_at = utcnow()
            session.commit()
            return self._user_row(row)

    @staticmethod
    def _user_row(row: HubUser) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "telegram_user_id": row.telegram_user_id,
            "username": row.username or "",
            "full_name": row.full_name or "",
            "notifications": bool(row.notifications),
            "takhfifan_notifications": bool(row.takhfifan_notifications),
        }

    def user(self, telegram_user_id: Any) -> dict[str, Any] | None:
        value = _tid(telegram_user_id)
        with self.db.session() as session:
            row = (
                session.query(HubUser)
                .filter(HubUser.telegram_user_id == value)
                .first()
            )
            return self._user_row(row) if row is not None else None

    def set_notifications(self, telegram_user_id: Any, enabled: bool) -> bool:
        value = _tid(telegram_user_id)
        with self.db.session() as session:
            row = (
                session.query(HubUser)
                .filter(HubUser.telegram_user_id == value)
                .first()
            )
            if row is None:
                return False
            row.notifications = bool(enabled)
            session.commit()
            return bool(row.notifications)

    def list_users(self, limit: int = 20) -> list[dict[str, Any]]:
        """Latest people who opened the bot, for the owner's user screen."""
        with self.db.session() as session:
            rows = (
                session.query(HubUser)
                .order_by(HubUser.last_seen_at.desc(), HubUser.id.desc())
                .limit(int(limit))
                .all()
            )
            return [
                {
                    **self._user_row(row),
                    "last_seen_at": row.last_seen_at,
                    "created_at": row.created_at,
                }
                for row in rows
            ]

    def notification_recipients(self) -> list[str]:
        """Only people who never opted out receive a broadcast."""
        with self.db.session() as session:
            rows = (
                session.query(HubUser.telegram_user_id)
                .filter(HubUser.notifications.is_(True))
                .all()
            )
            return [str(row[0]) for row in rows]

    # ------------------------------------------------------- takhfifan feed

    def set_takhfifan_notifications(self, telegram_user_id: Any,
                                    enabled: bool) -> bool:
        """The discount switch; the general notification switch is untouched."""
        value = _tid(telegram_user_id)
        with self.db.session() as session:
            row = (
                session.query(HubUser)
                .filter(HubUser.telegram_user_id == value)
                .first()
            )
            if row is None:
                return False
            row.takhfifan_notifications = bool(enabled)
            session.commit()
            return bool(row.takhfifan_notifications)

    def takhfifan_recipients(self) -> list[str]:
        """Only people who turned the discount switch on receive a discount."""
        with self.db.session() as session:
            rows = (
                session.query(HubUser.telegram_user_id)
                .filter(HubUser.takhfifan_notifications.is_(True))
                .all()
            )
            return [str(row[0]) for row in rows]

    def save_discounts(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Store each discount once; return only the rows that are new.

        The feed is polled on a timer, so the same item arrives repeatedly;
        the unique ``external_id`` is what keeps a notification exactly once.
        """
        prepared: list[tuple[str, dict[str, Any]]] = []
        for item in items or []:
            external_id = str(item.get("external_id") or "").strip()
            title = str(item.get("title") or "").strip()
            if not external_id or not title:
                continue
            prepared.append((external_id[:300], item))
        if not prepared:
            return []
        saved: list[dict[str, Any]] = []
        with self.db.session() as session:
            known = {
                str(row[0])
                for row in session.query(HubDiscount.external_id)
                .filter(
                    HubDiscount.external_id.in_(
                        [external_id for external_id, _ in prepared]
                    )
                )
                .all()
            }
            for external_id, item in prepared:
                if external_id in known:
                    continue
                known.add(external_id)
                row = HubDiscount(
                    external_id=external_id,
                    title=str(item.get("title") or "")[:400],
                    url=str(item.get("url") or "")[:1000],
                    price=_optional_amount(item.get("price")),
                    old_price=_optional_amount(item.get("old_price")),
                    discount_percent=_optional_amount(item.get("discount_percent")),
                )
                session.add(row)
                session.flush()
                saved.append(self._discount_row(row))
            session.commit()
        return saved

    def recent_discounts(self, limit: int = 3) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = (
                session.query(HubDiscount)
                .order_by(HubDiscount.found_at.desc(), HubDiscount.id.desc())
                .limit(max(1, int(limit)))
                .all()
            )
            return [self._discount_row(row) for row in rows]

    @staticmethod
    def _discount_row(row: HubDiscount) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "external_id": row.external_id,
            "title": row.title or "",
            "url": row.url or "",
            "price": row.price,
            "old_price": row.old_price,
            "discount_percent": row.discount_percent,
            "found_at": row.found_at,
        }

    def user_count(self) -> int:
        with self.db.session() as session:
            return int(session.query(func.count(HubUser.id)).scalar() or 0)

    # --------------------------------------------------------------- drafts

    def draft(self, telegram_user_id: Any) -> dict[str, Any] | None:
        value = _tid(telegram_user_id)
        with self.db.session() as session:
            row = session.get(HubDraft, value)
            if row is None:
                return None
            try:
                data = json.loads(row.data_json or "{}")
            except (TypeError, ValueError):
                data = {}
            return {
                "step": row.step or "",
                "data": data if isinstance(data, dict) else {},
                "updated_at": row.updated_at,
            }

    def save_draft(self, telegram_user_id: Any, step: str,
                   data: dict[str, Any]) -> None:
        value = _tid(telegram_user_id)
        if not value:
            return
        payload = json.dumps(data or {}, ensure_ascii=False, default=str)
        with self.db.session() as session:
            row = session.get(HubDraft, value)
            if row is None:
                session.add(HubDraft(telegram_user_id=value, step=step, data_json=payload))
            else:
                row.step = step
                row.data_json = payload
                row.updated_at = utcnow()
            session.commit()

    def clear_stale_draft(self, telegram_user_id: Any, *, hours: int = 24) -> bool:
        """Drop a form nobody came back to, so it cannot eat a later message."""
        draft = self.draft(telegram_user_id)
        stamp = (draft or {}).get("updated_at")
        if not isinstance(stamp, datetime):
            return False
        if utcnow() - stamp <= timedelta(hours=int(hours)):
            return False
        self.clear_draft(telegram_user_id)
        return True

    def clear_draft(self, telegram_user_id: Any) -> None:
        with self.db.session() as session:
            row = session.get(HubDraft, str(telegram_user_id or "").strip())
            if row is not None:
                session.delete(row)
                session.commit()

    # -------------------------------------------------------------- messages

    @staticmethod
    def message_kind_label(code: str) -> str:
        return MESSAGE_KINDS.get(code, code or "—")

    @staticmethod
    def message_status_label(code: str) -> str:
        return MESSAGE_STATUSES.get(code, code or "—")

    @staticmethod
    def cooperation_label(code: str) -> str:
        return COOPERATION_KINDS.get(code, code or "—")

    def add_message(self, kind: str, telegram_user_id: Any, body: str, *,
                    chat_id: Any = "", username: str = "", full_name: str = "",
                    subject: str = "", contact_value: str = "") -> dict[str, Any]:
        """Store one visitor message so the panel can list and answer it."""
        who = _tid(telegram_user_id)
        if not who.isdigit():
            raise ValueError("شناسهٔ عددی تلگرام لازم است")
        text = (body or "").strip()
        if not text:
            raise ValueError("متن پیام خالی است")
        with self.db.session() as session:
            row = HubMessage(
                kind=kind if kind in MESSAGE_KINDS else "contact",
                telegram_user_id=who,
                chat_id=_tid(chat_id),
                username=(username or "")[:128],
                full_name=(full_name or "")[:256],
                subject=(subject or "")[:120],
                body=text,
                contact_value=(contact_value or "")[:300],
                status="new",
            )
            session.add(row)
            session.commit()
            return self._message_row(row)

    @staticmethod
    def _message_row(row: HubMessage) -> dict[str, Any]:
        return {
            "id": int(row.id),
            "kind": row.kind or "contact",
            "kind_label": MESSAGE_KINDS.get(row.kind or "contact", "پیام"),
            "telegram_user_id": row.telegram_user_id,
            "chat_id": row.chat_id or "",
            "username": row.username or "",
            "full_name": row.full_name or "",
            "subject": row.subject or "",
            "body": row.body or "",
            "contact_value": row.contact_value or "",
            "status": row.status or "new",
            "status_label": MESSAGE_STATUSES.get(row.status or "new", "—"),
            "created_at": row.created_at,
        }

    def message(self, message_id: int | str) -> dict[str, Any] | None:
        try:
            value = int(message_id)
        except (TypeError, ValueError):
            return None
        with self.db.session() as session:
            row = session.get(HubMessage, value)
            return self._message_row(row) if row is not None else None

    def list_messages(self, *, kind: str | None = None, status: str | None = None,
                      limit: int = 15) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(HubMessage)
            if kind:
                query = query.filter(HubMessage.kind == kind)
            if status:
                query = query.filter(HubMessage.status == status)
            rows = (
                query.order_by(HubMessage.created_at.desc(), HubMessage.id.desc())
                .limit(max(1, int(limit)))
                .all()
            )
            return [self._message_row(row) for row in rows]

    def set_message_status(self, message_id: int | str, status: str) -> bool:
        if status not in MESSAGE_STATUSES:
            raise ValueError("وضعیت پیام شناخته نشده است")
        try:
            value = int(message_id)
        except (TypeError, ValueError):
            return False
        with self.db.session() as session:
            row = session.get(HubMessage, value)
            if row is None:
                return False
            row.status = status
            row.updated_at = utcnow()
            session.commit()
            return True

    def delete_message(self, message_id: int | str) -> bool:
        try:
            return self._delete(HubMessage, int(message_id))
        except (TypeError, ValueError):
            return False

    def message_counts(self) -> dict[str, Any]:
        with self.db.session() as session:
            total = int(session.query(func.count(HubMessage.id)).scalar() or 0)
            unread = int(
                session.query(func.count(HubMessage.id))
                .filter(HubMessage.status == "new")
                .scalar() or 0
            )
            return {"messages": total, "new_messages": unread}

    # ----------------------------------------------------------------- usage

    def track(self, section: str) -> None:
        """Count one opening of a section; never raises into a screen."""
        name = (section or "").strip()[:32]
        if not name:
            return
        try:
            with self.db.session() as session:
                row = session.get(HubUsage, name)
                if row is None:
                    session.add(HubUsage(section=name, hits=1, last_at=utcnow()))
                else:
                    row.hits = int(row.hits or 0) + 1
                    row.last_at = utcnow()
                session.commit()
        except Exception:  # noqa: BLE001 - statistics must never break a screen
            log.debug("hub usage %s not recorded", name, exc_info=True)

    def usage(self) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = session.query(HubUsage).order_by(HubUsage.hits.desc()).all()
            return [
                {"section": row.section, "hits": int(row.hits or 0),
                 "last_at": row.last_at}
                for row in rows
            ]

    def usage_total(self) -> int:
        with self.db.session() as session:
            return int(session.query(func.sum(HubUsage.hits)).scalar() or 0)

    # --------------------------------------------------------------- orders

    @staticmethod
    def category_label(code: str) -> str:
        return dict(ORDER_CATEGORIES).get(code, code or "—")

    @staticmethod
    def status_label(code: str) -> str:
        return ORDER_STATUSES.get(code, code or "—")

    @staticmethod
    def _order_row(row: HubOrder) -> dict[str, Any]:
        try:
            attachments = json.loads(row.attachments_json or "[]")
        except (TypeError, ValueError):
            attachments = []
        return {
            "id": int(row.id),
            "code": row.code,
            "telegram_user_id": row.telegram_user_id,
            "chat_id": row.chat_id or "",
            "username": row.username or "",
            "full_name": row.full_name or "",
            "title": row.title,
            "category": row.category,
            "category_label": HubService.category_label(row.category),
            "description": row.description or "",
            "budget_type": row.budget_type,
            "budget_type_label": BUDGET_TYPES.get(row.budget_type, row.budget_type),
            "budget_min": row.budget_min,
            "budget_max": row.budget_max,
            "currency": row.currency,
            "currency_label": CURRENCIES.get(row.currency, row.currency),
            "deadline": row.deadline or "",
            "urgency": row.urgency,
            "urgency_label": URGENCIES.get(row.urgency, row.urgency),
            "attachments": attachments if isinstance(attachments, list) else [],
            "contact_pref": row.contact_pref,
            "contact_pref_label": CONTACT_PREFS.get(row.contact_pref, row.contact_pref),
            "contact_value": row.contact_value or "",
            "status": row.status,
            "status_label": HubService.status_label(row.status),
            "admin_note": row.admin_note or "",
            "quote_amount": row.quote_amount,
            "quote_currency": row.quote_currency,
            "quote_note": row.quote_note or "",
            "quote_days": row.quote_days,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    def create_order(self, telegram_user_id: Any, chat_id: Any,
                     data: dict[str, Any], *, username: str = "",
                     full_name: str = "") -> dict[str, Any]:
        """Persist a submitted order and its first history event."""
        value = _tid(telegram_user_id)
        if not value.isdigit():
            raise ValueError("شناسهٔ عددی تلگرام لازم است")
        title = str(data.get("title") or "").strip()
        if not title:
            raise ValueError("عنوان پروژه لازم است")
        attachments = data.get("attachments") or []
        if not isinstance(attachments, list):
            attachments = []
        with self.db.session() as session:
            row = HubOrder(
                code="",
                telegram_user_id=value,
                chat_id=str(chat_id or ""),
                username=(username or "")[:128],
                full_name=(full_name or "")[:256],
                title=title[:300],
                category=str(data.get("category") or "other"),
                description=str(data.get("description") or ""),
                budget_type=str(data.get("budget_type") or "negotiable"),
                budget_min=self._int_or_none(data.get("budget_min")),
                budget_max=self._int_or_none(data.get("budget_max")),
                currency=str(data.get("currency") or "IRR"),
                deadline=str(data.get("deadline") or "")[:200],
                urgency=str(data.get("urgency") or "normal"),
                attachments_json=json.dumps(attachments[:10], ensure_ascii=False),
                contact_pref=str(data.get("contact_pref") or "telegram"),
                contact_value=str(data.get("contact_value") or "")[:300],
                status="submitted",
            )
            session.add(row)
            session.flush()
            row.code = f"HB-{int(row.id):05d}"
            session.add(
                HubOrderEvent(
                    order_id=int(row.id), kind="status", status="submitted",
                    actor=f"customer:{value}", text="سفارش ثبت شد", visible_to_customer=True,
                )
            )
            session.commit()
            return self._order_row(row)

    @staticmethod
    def _int_or_none(value: Any) -> int | None:
        if value in (None, "", 0):
            return 0 if value == 0 else None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def get_order(self, order_id: int | str) -> dict[str, Any] | None:
        with self.db.session() as session:
            row = None
            if isinstance(order_id, int) or str(order_id).isdigit():
                row = session.get(HubOrder, int(order_id))
            if row is None:
                row = (
                    session.query(HubOrder)
                    .filter(HubOrder.code == str(order_id))
                    .first()
                )
            return self._order_row(row) if row is not None else None

    def list_orders(self, *, telegram_user_id: Any = None,
                    status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.session() as session:
            query = session.query(HubOrder)
            if telegram_user_id is not None:
                query = query.filter(
                    HubOrder.telegram_user_id == str(telegram_user_id).strip()
                )
            if status:
                query = query.filter(HubOrder.status == status)
            rows = query.order_by(HubOrder.id.desc()).limit(int(limit)).all()
            return [self._order_row(row) for row in rows]

    def order_events(self, order_id: int, *, limit: int = 30) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = (
                session.query(HubOrderEvent)
                .filter(HubOrderEvent.order_id == int(order_id))
                .order_by(HubOrderEvent.id.desc())
                .limit(int(limit))
                .all()
            )
            return [
                {
                    "id": int(row.id),
                    "kind": row.kind,
                    "status": row.status or "",
                    "status_label": self.status_label(row.status or ""),
                    "actor": row.actor or "",
                    "text": row.text or "",
                    "visible_to_customer": bool(row.visible_to_customer),
                    "created_at": row.created_at,
                }
                for row in rows
            ]

    def add_event(self, order_id: int, kind: str, text: str, *, status: str = "",
                  actor: str = "owner", visible: bool = True) -> None:
        with self.db.session() as session:
            session.add(
                HubOrderEvent(
                    order_id=int(order_id), kind=kind, status=status, actor=actor,
                    text=text, visible_to_customer=bool(visible),
                )
            )
            session.commit()

    def set_status(self, order_id: int, status: str, *, actor: str = "owner",
                   note: str = "", notify: bool = True) -> dict[str, Any] | None:
        if status not in ORDER_STATUSES:
            raise ValueError("وضعیت نامعتبر است")
        with self.db.session() as session:
            row = session.get(HubOrder, int(order_id))
            if row is None:
                return None
            previous = row.status
            if previous == status and not note:
                return self._order_row(row)
            row.status = status
            if note:
                row.admin_note = note
            row.updated_at = utcnow()
            session.add(
                HubOrderEvent(
                    order_id=int(row.id), kind="status", status=status, actor=actor,
                    text=note or f"وضعیت از «{self.status_label(previous)}» به "
                                 f"«{self.status_label(status)}» تغییر کرد",
                    visible_to_customer=bool(notify),
                )
            )
            session.commit()
            return self._order_row(row)

    def set_quote(self, order_id: int, amount: int, *, currency: str = "IRR",
                  days: int | None = None, note: str = "",
                  actor: str = "owner") -> dict[str, Any] | None:
        with self.db.session() as session:
            row = session.get(HubOrder, int(order_id))
            if row is None:
                return None
            row.quote_amount = int(amount)
            row.quote_currency = currency if currency in CURRENCIES else "IRR"
            row.quote_days = int(days) if days else None
            if note:
                row.quote_note = note
            row.status = "quoted"
            row.updated_at = utcnow()
            session.add(
                HubOrderEvent(
                    order_id=int(row.id), kind="quote", status="quoted", actor=actor,
                    text="پیشنهاد قیمت ارسال شد", visible_to_customer=True,
                )
            )
            session.commit()
            return self._order_row(row)

    # ------------------------------------------------------------- dashboard

    def stats(self) -> dict[str, Any]:
        with self.db.session() as session:
            counts = dict(
                session.query(HubOrder.status, func.count(HubOrder.id))
                .group_by(HubOrder.status)
                .all()
            )
            return {
                "users": self.user_count(),
                "orders": int(session.query(func.count(HubOrder.id)).scalar() or 0),
                "by_status": {key: int(value) for key, value in counts.items()},
                "portfolio": int(session.query(func.count(HubPortfolio.id)).scalar() or 0),
                "active_portfolio": int(
                    session.query(func.count(HubPortfolio.id))
                    .filter(HubPortfolio.active.is_(True))
                    .scalar() or 0
                ),
                "messages": int(session.query(func.count(HubMessage.id)).scalar() or 0),
                "new_messages": int(
                    session.query(func.count(HubMessage.id))
                    .filter(HubMessage.status == "new")
                    .scalar() or 0
                ),
                "usage_total": int(session.query(func.sum(HubUsage.hits)).scalar() or 0),
            }


def recent_cutoff(days: int = 30) -> datetime:
    return utcnow() - timedelta(days=int(days))


__all__ = [
    "HubService", "CONTENT_DEFAULTS", "PRODUCT_DEFAULTS", "ORDER_CATEGORIES",
    "ORDER_STATUSES", "ORDER_STATUS_ORDER", "BUDGET_TYPES", "CURRENCIES",
    "URGENCIES", "CONTACT_PREFS", "SKILL_CATEGORIES", "CONTACT_KINDS",
    "RECORD_KINDS", "COOPERATION_KINDS", "MESSAGE_KINDS", "MESSAGE_STATUSES",
    "money", "recent_cutoff",
]

