from __future__ import annotations

import asyncio
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from ..branding import SUPPORT_HANDLE, SUPPORT_URL
from ..cooperation import router as coop_router
from ..cooperation import texts as coop_texts
from ..logging_setup import redact_text
from ..membership import GATE_MARKUP, GATE_TEXT, MembershipGate

log = logging.getLogger(__name__)

# A real Bot API token. Anything else can never send a picture, so the welcome
# path never opens the wire (the plain HTML still answers).
BOT_TOKEN_RE = re.compile(r"^\d{3,}:[A-Za-z0-9_-]{20,}$")

# --------------------------------------------------------------- help us gift
# A manual promotional reference code, not a coupon: nothing here validates,
# redeems, expires or discounts anything. The owner decides the discount by
# hand when the customer quotes this code during a sale.
HELP_PROMO_CODE = "HELP-2026"

HELP_US_BUTTON = "🤝 همکاری با ما"

HELP_US_WELCOME = (
    "👋 سلام!\n"
    "این ربات برای پشتیبانی فروش و همکاری است.\n"
    "اگر مایل به همکاری هستی، دکمهٔ «همکاری با ما» را بزن."
)

HELP_US_TEXT = (
    f"🎁 یه هدیه کوچیک برای تو!\n\n"
    f"ممنون که گزینه همکاری با ما رو انتخاب کردی ❤️\n\n"
    f"به پاس همراهی و لطفت، این کد اختصاصی رو برات در نظر گرفتیم:\n\n"
    f"{HELP_PROMO_CODE}\n\n"
    f"هر زمان قصد خرید داشتی، کافیه با ما تماس بگیری یا پیام بدی و این کد رو "
    f"اعلام کنی تا یک تخفیف ویژه برات در نظر بگیریم.\n\n"
    f"ممنون از اعتمادت و همراهیت ❤️"
)


HELP_US_JOIN = {"text": "🙋 می‌خوام همکار باشم", "callback_data": "h:join"}

# The cooperation flow is now one link per volunteer, handed out by the cloud
# (cloud/src/coop.js) so it works while this computer is off. The old local
# text promised five groups and a promo code, which the owner no longer wants.
HELP_US_INTRO = (
    "🤝 همکاری با ما\n\n"
    "دکمهٔ «همکاری با ما» را بزن تا یک لینک اختصاصی بگیری: همان لینک را باز کن، "
    "عضو شو و ربات ما را در گروه ادمین کن."
)

# The public /help answer: a short practical guide and the commands a visitor or
# customer can use. The old answer was only the support button, so a user who
# asked for help learned nothing about the bot.
USER_HELP_TEXT = (
    "📖 راهنمای استفاده و دستورها\n\n"
    "این ربات برای مدیریت اشتراک فوروارد تلگرام است.\n\n"
    "چطور شروع کنم؟\n"
    "۱) از «💎 مشاهده تعرفه‌ها و خرید اشتراک» یکی از پلن‌ها را انتخاب کن و "
    "مبلغ را کارت‌به‌کارت واریز کن.\n"
    "۲) تصویر رسید را همین‌جا بفرست؛ بعد از تایید مدیر، اشتراک فعال می‌شود.\n"
    "۳) توکن دو ربات BotFather را در پنل ثبت کن تا با getMe تایید شوند.\n"
    "۴) ربات را در کانال مبدأ و گروه‌های مقصد ادمین کن و کانال و لینک "
    "گروه‌ها را اضافه کن.\n"
    "۵) وضعیت حساب، سهمیهٔ روزانه و شروع انتشار را از «⚙️ وضعیت حساب و "
    "ربات‌های من» ببین.\n\n"
    "دستورها:\n"
    "/start — باز کردن منوی اصلی\n"
    "/plans — مشاهدهٔ تعرفه‌ها و خرید اشتراک\n"
    "/status — وضعیت حساب و اشتراک\n"
    "/help — همین راهنما\n\n"
    f"پشتیبانی رسمی: {SUPPORT_HANDLE}\n{SUPPORT_URL}"
)

# A plain message that only greets the bot gets a welcome instead of the
# «متوجه نشدم» answer. «Hello 123 😊» starts with a greeting word on purpose.
GREETING_RE = re.compile(
    r"^\s*(سلام|سلام\s*علیکم|علیک\s*سلام|درود|وقت\s*بخیر|صبح\s*بخیر|"
    r"عصر\s*بخیر|شب\s*بخیر|hi|hello|hey|hiya)\b",
    re.IGNORECASE,
)


def helper_finished_text() -> str:
    """No group is left to add: the volunteer finally gets the code."""
    return (
        "🎉 گروهی برای اضافه‌کردن نمانده — کار همکاری تمام شد.\n\n"
        + HELP_US_TEXT
    )


def helper_waiting_text(open_count: int) -> str:
    """Refuse a new batch while the helper still owes the owner a report."""
    return (
        f"⏳ {open_count} وظیفهٔ باز داری. اول همان‌ها را انجام بده و دکمهٔ «انجام شد» را بزن؛ "
        "وظیفهٔ جدید فقط وقتی می‌آید که مدیر همان وظیفه‌ها را تأیید کند."
    )


def helper_tasks_view(tasks: list[dict[str, Any]], promo_code: str,
                      *, fallback_bot_username: str = "",
                      batch_number: int = 0) -> tuple[str, dict[str, Any] | None]:
    """The volunteer task message and its inline buttons (owner and sub-bots)."""
    lines = [f"🤝 همکاری HELP-2026 | کد اختصاصی: {promo_code}"]
    if batch_number:
        lines.append(f"مرحلهٔ {batch_number} — {len(tasks)} گروه")
    lines += [
        "کاری که لازمه: ربات ما و ربات‌های خودت رو به گروه‌های زیر اضافه کن و ادمین کن.",
        "",
    ]
    for index, task in enumerate(tasks, start=1):
        lines.append(f"{index}) {task['destination']}")
        if task["invite_link"]:
            lines.append(f"   لینک گروه: {task['invite_link']}")
        elif task.get("external_id"):
            # Private groups without an invite link: the volunteer searches
            # the id/title in Telegram (they are usually already a member).
            lines.append(
                f"   شناسهٔ گروه: {task['external_id']} (لینک دعوت ثبت نشده)"
            )
        bot_username = task.get("bot_username") or fallback_bot_username
        if bot_username:
            lines.append(f"   ربات: @{bot_username}")
        else:
            lines.append("   ربات: یوزرنیم ربات را از مدیر بگیر")
    if tasks:
        lines += ["", "بعد از اضافه‌کردن ربات، دکمهٔ «انجام شد» همان گروه را بزن."]
    else:
        lines.append(
            "فعلاً گروه آزادی برای تخصیص نیست؛ هر وقت گروه جدید اضافه شود، "
            "از همین‌جا وظیفه می‌گیری."
        )
    keyboard = [
        [{
            "text": f"✅ انجام شد: {task['destination'][:18]}",
            "callback_data": f"h:done:{task['id']}",
        }]
        for task in tasks
    ]
    if tasks:
        keyboard.append([{"text": "♻️ وظیفه‌های بیشتر", "callback_data": "h:more"}])
    return "\n".join(lines), ({"inline_keyboard": keyboard} if keyboard else None)


def helper_claim_view(outcome: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """Message after a volunteer pressed «انجام شد» (confirmed or not).

    A confirmed task either hands out the next five groups or - when nothing
    is left to add - the reference code. An unconfirmed one keeps the same task
    open and offers the retry button, so a helper never skips the check.
    """
    promo = str(outcome.get("promo_code") or HELP_PROMO_CODE)
    tasks = outcome.get("tasks") or []
    title = str(outcome.get("task_title") or "")
    if tasks:
        text, markup = helper_tasks_view(
            tasks, promo, batch_number=int(outcome.get("batch_number") or 0)
        )
        return f"✅ مرحلهٔ قبل تأیید شد؛ مرحلهٔ بعد:\n\n{text}", markup
    if outcome.get("exhausted"):
        return helper_finished_text(), None
    if outcome.get("verified"):
        remaining = int(outcome.get("open_count") or 0)
        return (
            (
                f"✅ تأیید شد؛ ربات در «{title or 'این گروه'}» دیده شد.\n"
                f"{remaining} گروه دیگر از همین مرحله مانده؛ بعد از اضافه‌کردن ربات‌ها، "
                "دکمهٔ «انجام شد» همان گروه‌ها را بزن."
            ),
            None,
        )
    task_id = int(outcome.get("task_id") or 0)
    markup = {
        "inline_keyboard": [[{
            "text": f"✅ دوباره بررسی کن: {title[:18] or task_id}",
            "callback_data": f"h:done:{task_id}",
        }]]
    } if task_id else None
    reason = str(outcome.get("error") or "")
    if not outcome.get("checked"):
        return (
            "✅ ثبت شد؛ بررسی خودکار عضویت الان ممکن نشد"
            + (f" ({reason})" if reason else "")
            + ". مدیر عضویت را بررسی می‌کند و بعد از تأیید، گروه‌های بعدی را می‌گیری.",
            markup,
        )
    return (
        "⚠️ ربات هنوز در این گروه تأیید نشد"
        + (f": {reason}" if reason else "")
        + ". ربات ما و ربات خودت را اضافه و ادمین کن و دوباره «انجام شد» را بزن.",
        markup,
    )


class AdminBot:
    """Persian glass-panel Telegram menu (strict numeric-ID allow-list)."""

    # Shown to everyone (default scope). Nothing here reveals an admin screen.
    PUBLIC_COMMANDS = (
        ("start", "منوی اصلی و خرید اشتراک"),
        ("help", "راهنما"),
        ("menu", "نمایش مجدد منو"),
    )
    # Visible to the owner's per-chat scope and to per-bot menu admins.
    MENU_ADMIN_COMMANDS = frozenset({
        "start", "menu", "help", "status", "queue", "metrics", "capacity",
        "review", "unknown", "setup", "dryrun", "sources", "destinations",
        "accounts", "routes", "panel", "hub",
    })

    _COMMANDS = (
        ("start", "منوی شیشه‌ای اصلی"),
        ("menu", "نمایش مجدد منو"),
        ("panel", "لینک پنل شیشه‌ای"),
        ("help", "راهنمای دستورها"),
        ("status", "وضعیت سامانه"),
        ("queue", "وضعیت صف"),
        ("metrics", "متریک‌های ۲۴ ساعت"),
        ("capacity", "تحلیل ظرفیت"),
        ("review", "موارد منتظر بررسی"),
        ("unknown", "نتایج نامشخص"),
        ("setup", "آماده‌سازی اولین اجرا"),
        ("dryrun", "پیش‌نمایش ارسال"),
        ("sources", "منابع"),
        ("destinations", "مقصدها"),
        ("routes", "مسیرهای انتشار ترکیبی"),
        ("hub", "مرکز برند شخصی و سفارش‌ها"),
        ("dl", "دانلود لینک و ارسال فایل (اینستاگرام، یوتیوب، هر لینک)"),
        ("mp3", "دانلود فقط صدای/آهنگ یک لینک"),
        ("accounts", "حساب‌ها"),
        ("backup", "بکاپ رمزنگاری‌شده"),
        ("pause", "توقف سراسری"),
        ("resume", "ادامه انتشار"),
        ("admins", "مدیران این ربات"),
        ("addadmin", "افزودن مدیر با شناسه عددی"),
        ("deladmin", "حذف مدیر با شناسه عددی"),
    )

    def __init__(self, token: str, admin_ids: list[int], app,
                 api_base: str = "https://api.telegram.org", timeout: int = 30,
                 proxy_url: str = "",
                 panel_url: str = "http://127.0.0.1:8765/",
                 require_proxy: bool = False,
                 account_id: int | None = None) -> None:
        self.token = token
        self.admin_ids = set(admin_ids)
        # Which bot account this menu speaks for; per-bot admins live there.
        self.account_id = int(account_id) if account_id else None
        self.app = app
        self.api_base = api_base.rstrip("/")
        self.timeout = timeout
        self.panel_url = (panel_url or "").strip()
        # Last menu message per chat, so a fresh menu replaces the old one.
        self._menu_messages: dict[Any, int] = {}
        # Test seam for the link downloader: when set, it answers a link
        # message instead of the real download (never set in production).
        self._direct_download_sender: Any = None
        self._stop = asyncio.Event()
        # Same proxy transport as the publisher adapter (empty = unchanged).
        # require_proxy means the menu never bypasses a required tunnel.
        self.require_proxy = bool(require_proxy)
        self.proxy_url = ""
        self._opener = None
        try:
            from ..platforms.proxy import build_opener, resolve_proxy_url

            self.proxy_url = resolve_proxy_url(proxy_url)
            if self.proxy_url:
                self._opener = build_opener(self.proxy_url)
        except Exception as exc:  # noqa: BLE001 - panel must still start
            log.error("admin bot proxy configuration is invalid: %s", exc)
            self.proxy_url = ""
            self._opener = None
        # Role-based glass menus (owner control panel / customer panel).
        from .control_panel import ControlPanel

        self.control_panel = ControlPanel(self)
        # The personal-brand hub (resume, products, project orders). It is a
        # separate surface: when the service is unavailable every hub route is
        # a no-op and the previous customer flow answers instead.
        from ..hub.ui import HubUI

        self.hub = HubUI(self)
        # Forced channel membership for everyone who is not an admin.
        self.membership = MembershipGate(self._call)

    def _url(self, method: str) -> str:
        return f"{self.api_base}/bot{urllib.parse.quote(self.token, safe='')}/{method}"

    def _call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self._url(method), data=body,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        opener = self._opener
        if opener is not None:
            with opener.open(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        if self.require_proxy:
            from ..platforms.proxy import ProxyUnavailable

            raise ProxyUnavailable(
                "the required local tunnel listener is not configured; "
                "the admin panel refuses a direct connection"
            )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    async def send(self, chat_id: int | str, text: str,
                   reply_markup: dict[str, Any] | None = None,
                   parse_mode: str | None = None) -> int | None:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text[:4096]}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        try:
            result = await asyncio.to_thread(self._call, "sendMessage", payload)
        except Exception as exc:  # noqa: BLE001 - never crash the bot
            log.warning("admin bot send failed: %s", exc)
            return None
        try:
            return int((result or {}).get("result", {}).get("message_id") or 0) or None
        except (TypeError, ValueError):
            return None

    async def send_document(self, chat_id: int | str, document: str,
                            caption: str = "") -> int | None:
        """Re-send an already uploaded file by ``file_id`` (order attachments)."""
        payload: dict[str, Any] = {"chat_id": chat_id, "document": document}
        if caption:
            payload["caption"] = caption[:1024]
        try:
            result = await asyncio.to_thread(self._call, "sendDocument", payload)
        except Exception as exc:  # noqa: BLE001 - the text card still arrives
            log.warning("admin bot sendDocument failed: %s", exc)
            return None
        try:
            return int((result or {}).get("result", {}).get("message_id") or 0) or None
        except (TypeError, ValueError):
            return None

    async def send_typing(self, chat_id: int | str) -> None:
        """Show "typing…" while the assistant waits for the model."""
        try:
            await asyncio.to_thread(
                self._call, "sendChatAction",
                {"chat_id": chat_id, "action": "typing"},
            )
        except Exception as exc:  # noqa: BLE001 - cosmetic, never fatal
            log.debug("sendChatAction failed: %s", exc)

    async def send_photo(self, chat_id: int | str, photo: str, caption: str = "",
                         reply_markup: dict[str, Any] | None = None) -> int | None:
        """Send a picture by ``file_id`` (no re-upload needed)."""
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "photo": photo,
            "caption": caption[:1024],
        }
        if reply_markup is not None:
            payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        try:
            result = await asyncio.to_thread(self._call, "sendPhoto", payload)
        except Exception as exc:  # noqa: BLE001 - caller falls back to text
            log.warning("admin bot sendPhoto failed: %s", exc)
            return None
        try:
            return int((result or {}).get("result", {}).get("message_id") or 0) or None
        except (TypeError, ValueError):
            return None

    async def send_media(self, chat_id: int | str, path: Any, *,
                         kind: str = "document", caption: str = "") -> int | None:
        """Upload one local file to the chat (multipart, no re-encoding).

        Used by the link downloader: the file goes out as a video, an audio
        track, a photo or a document, whichever the extension says.
        """
        from pathlib import Path as _Path
        import mimetypes

        from ..downloader import telegram_method

        transport = self._branding_transport()
        if transport is None:
            return None
        target = _Path(str(path))
        try:
            content = target.read_bytes()
        except OSError as exc:
            log.warning("downloaded file is unreadable: %s", exc)
            return None
        method, field = telegram_method(kind)
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        fields: dict[str, Any] = {"chat_id": chat_id}
        if caption:
            fields["caption"] = caption[:1024]
        try:
            result = await asyncio.to_thread(
                transport, method, fields, [(field, target.name, content, mime)],
            )
        except Exception as exc:  # noqa: BLE001 - the chat still gets an answer
            log.warning("admin bot %s failed: %s", method, exc)
            return None
        try:
            return int((result or {}).get("result", {}).get("message_id") or 0) or None
        except (TypeError, ValueError):
            return None

    def _branding_transport(
        self,
    ) -> Callable[..., dict[str, Any]] | None:
        """Multipart-capable Bot API call for the welcome banner (or ``None``)."""
        if not BOT_TOKEN_RE.match(str(self.token or "")):
            return None
        from ..platforms.telegram_bot import TelegramBotAdapter

        adapter = TelegramBotAdapter(
            self.token, self.api_base, timeout=self.timeout,
            proxy_url=self.proxy_url, require_proxy=self.require_proxy,
        )

        def call(
            method: str,
            fields: dict[str, Any] | None = None,
            files: list[tuple[str, str, bytes, str]] | None = None,
        ) -> dict[str, Any]:
            return adapter._request(method, fields or {}, files=files)

        return call

    async def send_welcome(self, chat_id: int | str, text: str,
                           reply_markup: dict[str, Any] | None = None) -> None:
        """The branded greeting: the same banner and HTML every sub-bot sends.

        Both come from :mod:`mpp.branding`, so the main bot's customer section
        and a sub-bot look identical. If the picture cannot be sent (no banner
        on disk, a refused upload, the required tunnel down) the very same HTML
        is sent as a text message: the greeting is never half-delivered.
        """
        from ..branding import deliver_welcome, plain_text

        transport = self._branding_transport()
        delivered = False
        if transport is not None:
            try:
                delivered = await asyncio.to_thread(
                    deliver_welcome, transport, chat_id,
                    app=self.app, text=text, markup=reply_markup,
                    key=f"bot:{self.account_id or 0}",
                )
            except Exception as exc:  # noqa: BLE001 - the greeting must arrive
                log.warning("welcome banner failed: %s", exc)
        if not delivered:
            sent = await self.send(
                chat_id, text, reply_markup=reply_markup, parse_mode="HTML"
            )
            if sent is None:
                # Telegram refused the entities (or the wire failed): the same
                # greeting without tags is still a readable welcome.
                await self.send(chat_id, plain_text(text), reply_markup=reply_markup)

    @staticmethod
    def _receipt_caption(receipt: dict[str, Any], via: str = "") -> str:
        submitted = receipt.get("submitted_at")
        stamp = submitted.strftime("%Y-%m-%d %H:%M") if submitted else "—"
        username = str(receipt.get("telegram_username") or "")
        lines = [
            "🧾 رسید پرداخت جدید",
            f"👤 {receipt.get('full_name') or '—'}",
            f"یوزرنیم: {'@' + username if username else '—'}",
            f"شناسه عددی: {receipt.get('telegram_user_id') or '—'}",
            f"پلن: {receipt.get('plan_name') or '—'} | "
            f"مبلغ: {int(receipt.get('amount_toman') or 0):,} تومان",
            f"تاریخ ارسال: {stamp}",
        ]
        if via:
            lines.append(f"از ربات: @{via}")
        lines.append("وضعیت: در انتظار بررسی")
        return "\n".join(lines)[:1024]

    def _card_call(self, method: str, payload: dict[str, Any]) -> int:
        """One owner-facing card call; ``0`` means it did not land."""
        payload["reply_markup"] = json.dumps(
            payload["reply_markup"], ensure_ascii=False
        )
        try:
            result = self._call(method, payload)
        except Exception as exc:  # noqa: BLE001 - the text fallback runs next
            log.warning("receipt card %s failed: %s", method, exc)
            return 0
        try:
            return int((result or {}).get("result", {}).get("message_id") or 0)
        except (TypeError, ValueError):
            return 0

    def send_receipt_card(
        self, receipt: dict[str, Any], *, via: str = ""
    ) -> list[int]:
        """Send a receipt bought in *any* bot to every owner chat.

        This is the single review card: the photo, the facts and the two
        buttons. The picture is re-sent by ``file_id`` (no download), with a
        plain-text copy when Telegram refuses it, so an approval is never lost
        because of one bad image.
        """
        admins = sorted(int(value) for value in (self.admin_ids or []))
        if not admins or not receipt or not receipt.get("id"):
            return []
        caption = self._receipt_caption(receipt, via)
        keyboard = {"inline_keyboard": [[
            {
                "text": "✅ تایید و فعال‌سازی فوری",
                "callback_data": f"adm:pay:ok:{receipt['id']}",
            },
            {
                "text": "❌ رد فیش",
                "callback_data": f"adm:pay:no:{receipt['id']}",
            },
        ]]}
        delivered: list[int] = []
        for admin_id in admins:
            message_id = 0
            file_id = str(receipt.get("file_id") or "")
            if file_id:
                message_id = self._card_call("sendPhoto", {
                    "chat_id": admin_id, "photo": file_id,
                    "caption": caption, "reply_markup": keyboard,
                })
            if not message_id:
                message_id = self._card_call("sendMessage", {
                    "chat_id": admin_id, "text": caption, "reply_markup": keyboard,
                })
            if not message_id:
                continue
            delivered.append(admin_id)
            try:
                self.app.payments.mark_admin_message(
                    int(receipt["id"]), admin_id, message_id
                )
            except Exception:  # noqa: BLE001 - the card is already visible
                log.debug("could not remember the receipt card", exc_info=True)
        return delivered

    async def edit_caption(self, chat_id: int | str, message_id: int, caption: str,
                           reply_markup: dict[str, Any] | None = None) -> bool:
        """Edit the caption of a photo message (receipt review card)."""
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": int(message_id),
            "caption": caption[:1024],
        }
        if reply_markup is not None:
            payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        try:
            result = await asyncio.to_thread(self._call, "editMessageCaption", payload)
        except Exception as exc:  # noqa: BLE001 - old message falls back to send
            log.debug("receipt caption edit failed: %s", exc)
            return False
        return bool((result or {}).get("ok"))

    def _download_url(self, file_path: str) -> str:
        return (
            f"{self.api_base}/file/bot"
            f"{urllib.parse.quote(self.token, safe='')}/{file_path}"
        )

    def save_file(self, file_id: str, directory: Any, name: str = "receipt") -> str:
        """Download one Telegram file next to the database (best effort).

        Returns the saved path or an empty string; the receipt row keeps the
        ``file_id`` either way so the owner can always see the picture.
        """
        if not file_id:
            return ""
        result = self._call("getFile", {"file_id": file_id})
        file_path = str(((result or {}).get("result") or {}).get("file_path") or "")
        if not file_path:
            return ""
        request = urllib.request.Request(self._download_url(file_path))
        opener = self._opener
        if opener is not None:
            with opener.open(request, timeout=self.timeout) as response:
                payload = response.read()
        else:
            if self.require_proxy:
                from ..platforms.proxy import ProxyUnavailable

                raise ProxyUnavailable(
                    "the required local tunnel listener is not configured; "
                    "the admin panel refuses a direct connection"
                )
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = response.read()
        from pathlib import Path

        root = Path(directory)
        root.mkdir(parents=True, exist_ok=True)
        suffix = Path(file_path).suffix or ".jpg"
        target = root / f"{name}{suffix}"
        target.write_bytes(payload)
        return str(target)

    async def edit_message(self, chat_id: int | str, message_id: int, text: str,
                           reply_markup: dict[str, Any] | None = None,
                           parse_mode: str | None = None) -> bool:
        """Edit a screen in place. Returns False when Telegram refuses."""
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": int(message_id),
            "text": text[:4096],
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
        try:
            result = await asyncio.to_thread(self._call, "editMessageText", payload)
        except Exception as exc:  # noqa: BLE001 - old/expired message falls back to send
            log.debug("menu edit failed: %s", exc)
            return False
        return bool((result or {}).get("ok"))

    async def delete_message(self, chat_id: int | str, message_id: int) -> None:
        await self._delete_message(chat_id, message_id)

    async def _delete_message(self, chat_id: int | str, message_id: int) -> None:
        """Remove a menu this bot sent earlier (best effort, never fatal)."""
        try:
            await asyncio.to_thread(
                self._call, "deleteMessage",
                {"chat_id": chat_id, "message_id": message_id},
            )
        except Exception as exc:  # noqa: BLE001 - old message may be too old
            log.debug("previous menu message was not deleted: %s", exc)

    async def _send_menu(self, chat_id: int | str, text: str) -> None:
        """Send the glass menu and delete the previous menu in this chat."""
        previous = self._menu_messages.pop(chat_id, None)
        if previous:
            await self._delete_message(chat_id, previous)
        message_id = await self.send(
            chat_id, text, reply_markup=self._main_keyboard()
        )
        if message_id:
            self._menu_messages[chat_id] = message_id

    async def register_commands(self, *, strict: bool = False) -> None:
        """Publish a PUBLIC command menu and the full one only to owners.

        ``setMyCommands`` without a scope is global: every user of the bot saw
        ``/pause``, ``/addadmin`` and the rest. The default scope now carries
        only public commands, and each owner id gets the full list through a
        chat scope, so a normal user can never see (or use) the admin menu.
        """
        public = [
            {"command": name, "description": description}
            for name, description in self.PUBLIC_COMMANDS
        ]
        admin = [
            {"command": name, "description": description}
            for name, description in self._COMMANDS
        ]
        read_only = [
            item for item in admin
            if item["command"] in self.MENU_ADMIN_COMMANDS
        ]
        failures: list[Exception] = []
        targets: list[tuple[dict[str, Any], list[dict[str, str]]]] = [
            ({"type": "default"}, public),
        ]
        for owner_id in sorted(self.admin_ids):
            targets.append(({"type": "chat", "chat_id": int(owner_id)}, admin))
        owner_ids = {int(owner_id) for owner_id in self.admin_ids}
        for extra_id in self._bot_admin_ids():
            try:
                chat_id = int(str(extra_id).strip())
            except (TypeError, ValueError):
                continue
            if chat_id in owner_ids:
                # An owner who is also a per-bot admin keeps the full list,
                # never the read-only one written in the loop above.
                continue
            targets.append(({"type": "chat", "chat_id": chat_id}, read_only))
        for scope, commands in targets:
            try:
                await asyncio.to_thread(
                    self._call, "setMyCommands",
                    {"commands": commands, "scope": scope},
                )
            except Exception as exc:  # noqa: BLE001 - menu still works via buttons
                failures.append(exc)
                log.warning("bot command list was not refreshed for %s: %s", scope, exc)
        try:
            await asyncio.to_thread(
                self._call, "setChatMenuButton",
                {"menu_button": {"type": "commands"}},
            )
        except Exception as exc:  # noqa: BLE001 - optional cosmetic step
            failures.append(exc)
            log.debug("chat menu button was not updated: %s", exc)
        if strict and failures:
            raise failures[0]

    async def send_help_us_welcome(self, chat_id: int | str) -> None:
        """Entry point shown to anyone who opens the bot (no DB, no tasks)."""
        keyboard = {
            "inline_keyboard": [
                [{"text": HELP_US_BUTTON, "callback_data": "h:help"}],
            ]
        }
        await self.send(chat_id, HELP_US_WELCOME, reply_markup=keyboard)

    async def send_help_us(self, chat_id: int | str,
                           user: dict[str, Any] | None = None) -> None:
        """The «همکاری با ما» entry of the cooperation module.

        Anyone - with or without a subscription - may volunteer. The first tap
        shows the five actions; no group link is handed out before the person
        asks for one.
        """
        text, markup = coop_texts.welcome_view()
        await self.send(chat_id, text, reply_markup=markup)

    async def send_helper_tasks(self, chat_id: int | str, user: dict[str, Any] | None,
                                *, more: bool = False) -> None:
        """Self-service helper signup: register, hand out a batch of groups.

        The helper adds the owner's bot to the group manually (a bot cannot join
        by itself); pressing «انجام شد» records the claim for the owner to
        verify. No task is ever marked verified here.
        """
        helpers = getattr(self.app, "helpers", None)
        user = user or {}
        user_id = str(user.get("id") or "").strip()
        username = str(user.get("username") or "").strip()
        full_name = " ".join(
            part for part in (user.get("first_name"), user.get("last_name")) if part
        ).strip()
        if helpers is None or not user_id.isdigit():
            await self.send(
                chat_id, "برای ثبت همکاری، ربات را از منوی اصلی باز کن و دوباره تلاش کن."
            )
            return
        helper = helpers.register(
            user_id, username=username, full_name=full_name, actor="helper"
        )
        tasks = helpers.open_tasks(helper["id"])
        if more and tasks:
            # Never re-send the same list as if it were a fresh batch.
            await self.send(chat_id, helper_waiting_text(len(tasks)))
            return
        if not tasks:
            helpers.assign_batch(helper["id"], actor="helper")
            tasks = helpers.open_tasks(helper["id"])
        if tasks:
            text, markup = helper_tasks_view(tasks, helper["promo_code"])
        else:
            # Nothing is left to add: this is where the code is given.
            text, markup = helper_finished_text(), None
        await self.send(chat_id, text, reply_markup=markup)
        if helper.get("created"):
            label = full_name or (f"@{username}" if username else user_id)
            note = f"🤝 همکار جدید: {label} (id {user_id}) | {len(tasks)} وظیفه"
            for admin_id in sorted(self.admin_ids):
                await self.send(admin_id, note)

    async def _helper_done(self, chat_id: int | str, user: dict[str, Any] | None,
                           raw_task_id: str) -> None:
        """The helper says the bots are added: the bot itself verifies that.

        The membership check is a real network call, so it runs off the bot's
        event loop; the answer decides whether the next five groups or the
        reference code comes next.
        """
        helpers = getattr(self.app, "helpers", None)
        user_id = str((user or {}).get("id") or "")
        try:
            task_id = int(raw_task_id)
            if helpers is None:
                raise ValueError("سیستم همکاران در دسترس نیست")
            outcome = await asyncio.to_thread(
                helpers.submit_claim, user_id, task_id, checker=self.app
            )
        except (TypeError, ValueError) as exc:
            await self.send(chat_id, f"ثبت نشد: {exc}")
            return
        text, markup = helper_claim_view(outcome)
        await self.send(chat_id, text, reply_markup=markup)

    async def _cooperation_action(self, chat_id: int | str,
                                  user: dict[str, Any], data: str) -> None:
        """Route the cooperation module's buttons for the manager bot.

        The routing itself lives in one place (``cooperation.router``); this
        method only runs it off the event loop and sends the answer. The owner
        gets one extra screen — the volunteer report queue — and nothing else.
        """
        service = getattr(self.app, "cooperation", None)
        if service is None:
            await self.send(chat_id, "⚙️ سیستم همکاری در دسترس نیست.")
            return
        try:
            outcome = await asyncio.to_thread(
                coop_router.handle, service,
                user=user, data=data, is_admin=self._allowed(user.get("id")),
            )
        except Exception:  # noqa: BLE001 - one bad tap must not kill the bot
            log.exception("cooperation callback failed")
            await self.send(chat_id, "⚙️ پردازش این درخواست ممکن نشد؛ دوباره تلاش کن.")
            return
        kind = str(outcome.get("kind") or "")
        if kind == "back":
            await self.send_home(chat_id)
            return
        if kind == "alert":
            await self.send(chat_id, str(outcome.get("alert") or ""))
            return
        await self.send(
            chat_id, str(outcome.get("text") or ""),
            reply_markup=outcome.get("markup"),
        )

    async def send_home(self, chat_id: int | str) -> None:
        """Fresh glass menu landing view."""
        stop = self.app.state.is_global_stop()
        text = (
            "🪟 پنل شیشه‌ای فرماندهی فورواردر\n"
            "منوی تازه با چیدمان جدید آماده است.\n\n"
            f"حالت: {'Mock (تمرینی)' if self.app.config.mock_mode else 'واقعی'}\n"
            f"توقف سراسری: {'⏸ فعال' if stop else '▶️ خیر'}\n\n"
            "دکمهٔ «باز کردن پنل شیشه‌ای» نسخهٔ گرافیکی همین منو را باز می‌کند."
        )
        await self._send_menu(chat_id, text)

    async def _send_panel(self, chat_id: int | str) -> None:
        if not self.panel_url:
            await self.send(
                chat_id,
                "آدرس پنل شیشه‌ای تنظیم نشده است (telegram.panel_url در settings.toml).",
            )
            return
        self._menu_messages.pop(chat_id, None)
        keyboard = {
            "inline_keyboard": [
                [{"text": "🪟 باز کردن پنل شیشه‌ای", "url": self.panel_url}],
                [{"text": "⬅️ بازگشت به منو", "callback_data": "m:home"}],
            ]
        }
        await self.send(
            chat_id,
            "🪟 پنل شیشه‌ای فرماندهی فورواردر\n" + self.panel_url,
            reply_markup=keyboard,
        )

    async def _answer(self, callback_id: str, text: str, *, alert: bool = False) -> None:
        payload: dict[str, Any] = {
            "callback_query_id": callback_id, "text": text[:200],
        }
        if alert:
            payload["show_alert"] = True
        try:
            await asyncio.to_thread(self._call, "answerCallbackQuery", payload)
        except Exception as exc:  # noqa: BLE001 - never crash the bot
            log.warning("admin bot answer failed: %s", exc)

    def _bot_admin_ids(self) -> list[str]:
        """Extra managers stored for this bot (owner IDs are separate)."""
        service = getattr(self.app, "bot_admins", None)
        if service is None or self.account_id is None:
            return []
        try:
            return service.list_ids(self.account_id)
        except Exception:  # a DB hiccup must not lock the owner out
            log.warning("per-bot admins could not be loaded", exc_info=True)
            return []

    def _allowed(self, user_id: Any) -> bool:
        try:
            value = int(user_id)
        except (TypeError, ValueError):
            return False
        if value in self.admin_ids:
            return True
        return str(value) in self._bot_admin_ids()

    def _is_owner(self, user_id: Any) -> bool:
        try:
            return int(user_id) in self.admin_ids
        except (TypeError, ValueError):
            return False

    async def _send_admins(self, chat_id: int | str) -> None:
        owners = sorted(self.admin_ids)
        extra = self._bot_admin_ids()
        lines = ["👤 مدیران این ربات:", "", "مالک (همیشه مجاز):"]
        lines += [f"• {value}" for value in owners] or ["—"]
        lines += ["", "مدیران اضافه‌شده:"]
        lines += [f"• {value}" for value in extra] or ["—"]
        lines += ["", "افزودن: /addadmin 123456789", "حذف: /deladmin 123456789"]
        await self.send(chat_id, "\n".join(lines))

    async def _add_admin(self, chat_id: int | str, user_id: Any, argument: str) -> None:
        if not self._is_owner(user_id):
            await self.send(chat_id, "فقط مالک ربات می‌تواند مدیر اضافه کند.")
            return
        service = getattr(self.app, "bot_admins", None)
        if service is None or self.account_id is None:
            await self.send(
                chat_id,
                "این ربات در فهرست ربات‌ها ثبت نشده است؛ مدیران را از پنل «ربات‌ها» تنظیم کن.",
            )
            return
        try:
            record = service.add(
                self.account_id, argument, actor=f"bot:{user_id}"
            )
        except ValueError as exc:
            await self.send(chat_id, f"ثبت نشد: {exc}")
            return
        value = record["telegram_user_id"]
        await self.send(
            chat_id,
            f"✅ شناسهٔ {value} مدیر این ربات شد.\n"
            "از این به بعد /start را بزند و منو را ببیند.",
        )

    async def _del_admin(self, chat_id: int | str, user_id: Any, argument: str) -> None:
        if not self._is_owner(user_id):
            await self.send(chat_id, "فقط مالک ربات می‌تواند مدیر حذف کند.")
            return
        service = getattr(self.app, "bot_admins", None)
        if service is None or self.account_id is None:
            await self.send(chat_id, "این ربات در فهرست ربات‌ها ثبت نشده است.")
            return
        value = str(argument or "").strip()
        if not value.isdigit():
            await self.send(chat_id, "شناسهٔ عددی را بفرست: /deladmin 123456789")
            return
        removed = service.remove(self.account_id, value, actor=f"bot:{user_id}")
        await self.send(
            chat_id,
            f"✅ {value} از مدیران حذف شد." if removed else f"{value} در فهرست مدیران نبود.",
        )

    def _main_keyboard(self) -> dict[str, Any]:
        """Rebuilt glass menu: compact 3-column grid plus the panel link."""
        rows: list[list[dict[str, Any]]] = []
        if self.panel_url:
            rows.append([{"text": "🪟 باز کردن پنل شیشه‌ای", "url": self.panel_url}])
        rows += [
            [
                {"text": "📊 وضعیت", "callback_data": "m:status"},
                {"text": "📥 صف", "callback_data": "m:queue"},
                {"text": "📈 متریک", "callback_data": "m:metrics"},
            ],
            [
                {"text": "🧮 ظرفیت", "callback_data": "m:capacity"},
                {"text": "🕳 شکاف‌ها", "callback_data": "m:gaps"},
                {"text": "💾 بکاپ", "callback_data": "m:backup"},
            ],
            [
                {"text": "🔍 بررسی", "callback_data": "m:review"},
                {"text": "⚠️ نامشخص", "callback_data": "m:unknown"},
                {"text": "🧪 پیش‌نمایش", "callback_data": "m:dryrun"},
            ],
            [
                {"text": "📡 منابع", "callback_data": "m:sources"},
                {"text": "🎯 مقاصد", "callback_data": "m:destinations"},
                {"text": "👤 حساب‌ها", "callback_data": "m:accounts"},
            ],
            [{"text": "🧭 مسیرهای انتشار", "callback_data": "m:routes"}],
            [{"text": "🚦 آماده‌سازی اولین اجرا", "callback_data": "m:setup"}],
            [
                {"text": "⏸ توقف سراسری", "callback_data": "m:pause"},
                {"text": "▶️ ادامه انتشار", "callback_data": "m:resume"},
            ],
        ]
        return {"inline_keyboard": rows}

    async def _menu_action(self, chat_id: int | str, name: str) -> None:
        if name in {"home", "status"}:
            await self.send_home(chat_id)
        elif name == "queue":
            await self._send_menu(chat_id, self.app.queue_text())
        elif name == "metrics":
            await self._send_menu(chat_id, self.app.metrics_text(24))
        elif name == "capacity":
            await self._send_menu(chat_id, self.app.capacity_text())
        elif name == "gaps":
            await self._send_gaps(chat_id)
        elif name == "backup":
            rec = self.app.create_backup("manual")
            await self._send_menu(
                chat_id, f"💾 بکاپ رمزنگاری‌شده ساخته شد:\n{rec['path']}"
            )
        elif name == "review":
            await self.send_review(chat_id)
        elif name == "unknown":
            await self.send_unknown(chat_id)
        elif name == "dryrun":
            await self.send_dryrun(chat_id)
        elif name == "sources":
            await self._send_topology(chat_id, "sources")
        elif name == "destinations":
            await self._send_topology(chat_id, "destinations")
        elif name == "routes":
            await self._send_routes(chat_id)
        elif name == "accounts":
            await self._send_topology(chat_id, "accounts")
        elif name == "setup":
            await self.send_setup(chat_id)
        elif name == "pause":
            self.app.set_global_stop(True)
            await self._send_menu(chat_id, "⏸ انتشار متوقف شد (GLOBAL_STOP).")
        elif name == "resume":
            self.app.set_global_stop(False)
            await self._send_menu(chat_id, "▶️ انتشار از سر گرفته شد.")
        elif name == "panel":
            await self._send_panel(chat_id)

    async def _helper_update(self, chat_id: Any, text: str,
                             user: dict[str, Any] | None = None) -> None:
        """The public side of the bot: the Help Us entry and its reward.

        Nothing here depends on destinations, tasks or a customer record, so
        the code is shown even when no group or task is left.
        """
        command, _, argument = text.partition(" ")
        words = {command, argument.strip(), text.strip()}
        if text.strip() == HELP_US_BUTTON:
            await self.send_help_us(chat_id, user)
        elif command in {"/start", "/help", "/menu"}:
            if argument.strip().lower() in {"help", "help_us", "gift"}:
                await self.send_help_us(chat_id, user)
            else:
                await self.send_help_us_welcome(chat_id)
        elif words & {"/help_us", "/gift"}:
            await self.send_help_us(chat_id, user)
        else:
            await self.send(chat_id, "⛔️ شما در فهرست مدیران نیستید.")

    async def _member(self, user_id: Any, *, refresh: bool = False) -> bool | None:
        """The channel check is a network call: keep it off the event loop.

        ``MembershipGate.check`` uses ``urllib`` with a timeout, so calling it
        directly froze every other chat for the length of that timeout when the
        API was slow (K-093).
        """
        return await asyncio.to_thread(self.membership.check, user_id, refresh=refresh)

    async def handle_update(self, update: dict[str, Any]) -> None:
        callback = update.get("callback_query")
        if callback:
            chat_id = ((callback.get("message") or {}).get("chat") or {}).get("id")
            user = callback.get("from") or {}
            user_id = user.get("id")
            data = str(callback.get("data") or "")
            if chat_id and user_id and not self._allowed(user_id):
                if data == "join:check":
                    await self._answer(str(callback.get("id") or ""), "")
                    if await self._member(user_id, refresh=True):
                        await self.control_panel.start(chat_id, user_id, user=user)
                    else:
                        await self.send(chat_id, GATE_TEXT, reply_markup=GATE_MARKUP)
                    return
                if await self._member(user_id) is False:
                    await self._answer(str(callback.get("id") or ""), "")
                    await self.send(chat_id, GATE_TEXT, reply_markup=GATE_MARKUP)
                    return
        # The brand hub answers its own "hub:" buttons for every role (the
        # admin screens inside it re-check the owner id themselves). A hub
        # failure is logged and never stops the forwarder's own menus.
        if callback:
            try:
                if await self.hub.handle_callback(callback):
                    return
            except Exception:  # noqa: BLE001 - one module must not break the bot
                log.exception("hub callback failed")
        if callback and await self.control_panel.handle_callback(callback):
            return
        if callback:
            await self._handle_callback(callback)
            return

        message = update.get("message") or {}
        chat_id = message.get("chat", {}).get("id")
        sender = message.get("from") or {}
        user_id = sender.get("id")
        if chat_id and user_id and not self._allowed(user_id):
            # One gate for every customer entry point: /start, the Help Us
            # flow, receipts and the assistant all sit behind the channel.
            opening = str(message.get("text") or "").strip().startswith("/start")
            if await self._member(user_id, refresh=opening) is False:
                await self.send(chat_id, GATE_TEXT, reply_markup=GATE_MARKUP)
                return
        if chat_id and user_id and self.hub.expects_photo(user_id):
            # A picture that belongs to an open hub flow (order attachment,
            # portfolio cover, product image) is content, not a payment receipt
            # and not a prompt answer.
            try:
                if await self.hub.handle_photo(chat_id, user_id, message):
                    return
            except Exception:  # noqa: BLE001 - see the callback guard above
                log.exception("hub photo handling failed")
        if chat_id and user_id and message.get("contact"):
            if await self.control_panel.handle_contact(chat_id, user_id, message):
                return
        # A receipt picture is content, not a prompt answer: it is routed
        # before the text/FSM checks so the two can never collide.
        if (
            chat_id
            and user_id
            and self._receipt_payload(message)[0]
            and await self.control_panel.handle_receipt(chat_id, user_id, message)
        ):
            return
        text = (message.get("text") or "").strip()
        message_id = message.get("message_id")
        if not chat_id or not text:
            return

        if self._allowed(user_id) and await self.control_panel.handle_auth_text(
            chat_id, user_id, text, message_id
        ):
            return
        if await self.control_panel.handle_prompt(chat_id, user_id, text, message_id):
            return
        # An open hub form (order wizard or an admin field editor) owns the
        # next plain-text line for either role.
        try:
            if await self.hub.handle_text(chat_id, user_id, text, message):
                return
        except Exception:  # noqa: BLE001 - one module must not break the bot
            log.exception("hub text handling failed")

        command, _, argument = text.partition(" ")
        argument = argument.strip()

        if not self._allowed(user_id):
            if text.strip() == HELP_US_BUTTON or command in {"/help_us", "/gift"}:
                await self._helper_update(chat_id, text, sender)
            elif command == "/help":
                await self._send_user_help(chat_id)
            elif command in {"/start", "/menu"}:
                # The brand identity is the front door for every visitor, a
                # newcomer and an existing subscriber alike. The forwarder
                # funnel is a destination *inside* this menu, never a redirect
                # from it: only the «فوروارد» button or an explicit /panel opens
                # it. This is what keeps /start from ever running onboarding.
                has_hub = getattr(self.app, "hub", None) is not None
                if has_hub:
                    await self.hub.start(chat_id, user_id, user=sender)
                else:
                    await self.control_panel.start(chat_id, user_id, user=sender)
            elif command == "/panel":
                # An explicit request for the subscription panel. Read-only
                # lookup: opening it never registers a newcomer.
                await self.control_panel.start(chat_id, user_id, user=sender)
            else:
                # Free text from a customer: the AI assistant answers when it is
                # enabled, otherwise the usual customer panel is shown.
                await self.control_panel.customer_message(
                    chat_id, user_id, text, user=sender
                )
            return

        if command in {"/start", "/menu"}:
            if self._is_owner(user_id):
                await self.control_panel.start(chat_id, user_id, user=sender)
            else:
                # Per-bot menu admins keep their existing scoped menu.
                await self.send_home(chat_id)
        elif command == "/help":
            if self._is_owner(user_id):
                await self.send(
                    chat_id,
                    self._help(),
                    reply_markup={
                        "inline_keyboard": [[
                            {
                                "text": "🪟 کنترل‌پنل مدیریت",
                                "callback_data": "adm:home",
                            },
                        ]]
                    },
                )
            else:
                await self._send_user_help(chat_id)
        elif command == "/panel":
            await self._send_panel(chat_id)
        elif command == "/status":
            await self._send_menu(chat_id, self.app.status_text())
        elif command == "/queue":
            await self.send(chat_id, self.app.queue_text())
        elif command == "/metrics":
            await self.send(chat_id, self.app.metrics_text(24))
        elif command == "/capacity":
            await self.send(chat_id, self.app.capacity_text())
        elif command == "/gaps":
            await self._send_gaps(chat_id)
        elif command == "/backup":
            rec = self.app.create_backup("manual")
            await self.send(chat_id, f"💾 بکاپ رمزنگاری‌شده ساخته شد:\n{rec['path']}")
        elif command == "/pause":
            self.app.set_global_stop(True)
            await self.send(chat_id, "⏸ انتشار متوقف شد (GLOBAL_STOP).")
        elif command == "/resume":
            self.app.set_global_stop(False)
            await self.send(chat_id, "▶️ انتشار از سر گرفته شد.")
        elif command == "/sources":
            await self._send_topology(chat_id, "sources")
        elif command == "/destinations":
            await self._send_topology(chat_id, "destinations")
        elif command == "/routes":
            await self._send_routes(chat_id)
        elif command == "/hub":
            await self.hub.show_admin(chat_id)
        elif command == "/accounts":
            await self._send_topology(chat_id, "accounts")
        elif command == "/admins":
            await self._send_admins(chat_id)
        elif command == "/addadmin":
            await self._add_admin(chat_id, user_id, argument)
        elif command == "/deladmin":
            await self._del_admin(chat_id, user_id, argument)
        elif command in ("/disableaccount", "/enableaccount"):
            await self._set_account_enabled(
                chat_id, user_id, argument, enabled=command == "/enableaccount"
            )
        elif command == "/addsource":
            await self._add_source(chat_id, argument)
        elif command == "/approvesource":
            await self._set_source_permission(chat_id, argument, approve=True)
        elif command == "/denysource":
            await self._set_source_permission(chat_id, argument, approve=False)
        elif command == "/adddest":
            await self._add_destination(chat_id, argument)
        elif command == "/setup":
            await self.send_setup(chat_id)
        elif command == "/dryrun":
            await self.send_dryrun(chat_id)
        elif command == "/arm":
            self.app.arm_first_run()
            # The engine may be the GUI's background thread; an explicit /arm
            # from the owner is also the per-process live confirmation, so
            # forwarding actually starts instead of staying silently blocked.
            self.app.live_confirmed = True
            await self.send(chat_id, "✅ شروع فوروارد واقعی تأیید شد.")
        elif command == "/disarm":
            self.app.arm_first_run(disarm=True)
            self.app.live_confirmed = False
            await self.send(chat_id, "⏸ انتشار واقعی تا تأیید مجدد متوقف شد.")
        elif command == "/review":
            await self.send_review(chat_id)
        elif command == "/unknown":
            await self.send_unknown(chat_id)
        elif command == "/approve":
            await self._decide(chat_id, argument, approve=True)
        elif command == "/reject":
            await self._decide(chat_id, argument, approve=False)
        elif command in {"/dl", "/download", "/mp3"}:
            if not await self._maybe_download(
                chat_id, argument or text, audio_only=command == "/mp3"
            ):
                await self.send(
                    chat_id,
                    "یک لینک بفرست؛ مثال:\n/dl https://www.instagram.com/reel/xxxx\n"
                    "/mp3 https://www.youtube.com/watch?v=xxxx",
                )
        elif text.startswith("/"):
            await self._send_menu(chat_id, "دستور ناشناخته. /help را ببینید.")
        else:
            # A group waiting for a new identifier: the owner's next plain
            # message is that identifier. With no fix in progress this returns
            # None and the normal home screen shows.
            service = getattr(self.app, "cooperation", None)
            handled = None
            if service is not None:
                try:
                    handled = await asyncio.to_thread(
                        coop_router.handle_admin_text, service, str(user_id), text
                    )
                except Exception:  # noqa: BLE001 - never lose the home screen
                    log.exception("cooperation fix text failed")
            if handled is not None:
                await self.send(chat_id, handled[0], reply_markup=handled[1])
                return
            if await self._maybe_download(chat_id, text):
                return
            await self._fallback_help(chat_id, text)

    @staticmethod
    def _receipt_payload(message: dict[str, Any]) -> tuple[str, str]:
        """(file_id, file_unique_id) of a photo or an image document."""
        photos = message.get("photo") or []
        if photos:
            best = photos[-1] or {}
            return str(best.get("file_id") or ""), str(best.get("file_unique_id") or "")
        document = message.get("document") or {}
        mime = str(document.get("mime_type") or "")
        name = str(document.get("file_name") or "").lower()
        if document.get("file_id") and (
            mime.startswith("image/")
            or name.endswith((".jpg", ".jpeg", ".png", ".webp"))
        ):
            return (
                str(document.get("file_id") or ""),
                str(document.get("file_unique_id") or ""),
            )
        return "", ""

    async def _maybe_download(self, chat_id: int | str, text: str, *,
                              audio_only: bool = False) -> bool:
        """Download a link the owner sent and reply with the file.

        Returns ``False`` when the message holds no link (or the downloader is
        off), so every existing text route keeps its previous behaviour.
        """
        from ..downloader import (
            DownloadError,
            HeavyWorkDeferred,
            first_url,
            wants_audio,
        )

        downloader = getattr(self.app, "downloader", None)
        if downloader is None or not bool(getattr(downloader.config, "enabled", False)):
            return False
        url = first_url(text)
        if not url:
            return False
        if self._direct_download_sender is not None:
            # Tests inject the sender: no network and no upload in a unit run.
            await self._direct_download_sender(chat_id, url, audio_only)
            return True
        await self.send(chat_id, "⏳ در حال دانلود…")
        try:
            item = await downloader.fetch(
                url, audio_only=bool(audio_only or wants_audio(text))
            )
        except HeavyWorkDeferred as exc:
            # Safe mode on the 512 MB server: hand the heavy download to the
            # owner PC (claimed once through the server database).
            queued = False
            try:
                from ..coordination import enqueue_helper_task

                db = getattr(self.app, "db", None)
                if db is not None:
                    enqueue_helper_task(
                        db, url, chat_id,
                        audio_only=bool(audio_only or wants_audio(text)),
                    )
                    queued = True
            except Exception:  # noqa: BLE001 - never lose the answer
                log.warning("could not queue the heavy download for the PC", exc_info=True)
            if queued:
                await self.send(
                    chat_id,
                    "⏳ این فایل از سقف امن سرور بزرگ‌تر یا سنگین‌تر است؛ برای کامپیوتر "
                    "کنار گذاشته شد و وقتی کامپیوتر روشن باشد دانلود و ارسال می‌شود.\n"
                    f"({redact_text(str(exc))})",
                )
            else:
                await self.send(chat_id, f"⛔️ دانلود نشد: {redact_text(str(exc))}")
            return True
        except DownloadError as exc:
            await self.send(chat_id, f"⛔️ دانلود نشد: {redact_text(str(exc))}")
            return True
        except Exception as exc:  # noqa: BLE001 - a bad link must not stop the bot
            log.warning("link download failed: %s", exc)
            await self.send(chat_id, f"⛔️ دانلود نشد: {redact_text(str(exc))}")
            return True
        caption = f"{item.title}\n{item.size_label}" if item.title else item.size_label
        if await self.send_media(chat_id, item.path, kind=item.kind, caption=caption) is None:
            await self.send(
                chat_id,
                "فایل دانلود شد ولی تلگرام آن را نپذیرفت (سقف آپلود ربات ۵۰MB است).\n"
                f"مسیر فایل: {item.path}",
            )
        return True

    async def _send_gaps(self, chat_id: int | str) -> None:
        gaps = self.app.open_gaps(limit=15)
        if not gaps:
            await self.send(chat_id, "هیچ شکاف بازی در منابع دیده نشده است.")
            return
        lines = ["شکاف‌های باز در توالی پیام‌های منبع:"]
        for gap in gaps:
            lines.append(
                f"#{gap['id']} | منبع {gap['source_id']} | از {gap['after']} تا {gap['before']} ({gap['size']} پیام)"
            )
        await self.send(chat_id, "\n".join(lines))

    async def send_review(self, chat_id: int | str, limit: int = 10) -> None:
        rows = self.app.review_rows(limit)
        if not rows:
            await self.send(chat_id, "موردی برای بررسی نیست.")
            return
        lines = ["تحویل‌های منتظر بررسی (برای اقدام، دکمه را بزنید):"]
        for row in rows:
            lines.append(f"#{row[0]} | {row[2]} | {row[3]}")
        keyboard = {
            "inline_keyboard": [
                [
                    {"text": f"✅ تأیید #{row[0]}", "callback_data": f"approve:{row[0]}"},
                    {"text": f"⛔️ رد #{row[0]}", "callback_data": f"reject:{row[0]}"},
                ]
                for row in rows
            ]
        }
        await self.send(chat_id, "\n".join(lines), reply_markup=keyboard)

    async def send_unknown(self, chat_id: int | str, limit: int = 10) -> None:
        rows = self.app.unknown_rows(limit)
        if not rows:
            await self.send(chat_id, "مورد نامشخصی (unknown_result) وجود ندارد.")
            return
        lines = ["⚠️ تحویل‌های با نتیجه نامشخص (تکرار خودکار ممنوع — پس از بررسی کانال تصمیم بگیرید):"]
        keyboard_rows = []
        for row in rows:
            title = row.get("title") or row["destination"]
            reason = row.get("reason") or row.get("error_code") or ""
            lines.append(f"#{row['id']} | {title} | {reason}")
            keyboard_rows.append([
                {"text": f"✔️ ارسال شده #{row['id']}", "callback_data": f"unk_sent:{row['id']}"},
                {"text": f"🔁 ارسال مجدد #{row['id']}", "callback_data": f"unk_resend:{row['id']}"},
                {"text": f"🛑 توقف #{row['id']}", "callback_data": f"unk_stop:{row['id']}"},
            ])
        await self.send(chat_id, "\n".join(lines), reply_markup={"inline_keyboard": keyboard_rows})

    async def _handle_callback(self, callback: dict[str, Any]) -> None:
        message = callback.get("message") or {}
        chat_id = message.get("chat", {}).get("id")
        user_id = (callback.get("from") or {}).get("id")
        callback_id = callback.get("id", "")
        data = callback.get("data") or ""
        if data == "h:help":
            # Any chat may start the cooperation flow: five groups first, and
            # the reference code only when nothing is left to add.
            await self._answer(callback_id, "🤝")
            if chat_id:
                await self.send_help_us(chat_id, callback.get("from") or {})
            return
        if data in {"h:join", "h:more"}:
            # Anyone may volunteer; the helper only gets their own open tasks.
            await self._answer(callback_id, "در حال آماده‌سازی وظیفه‌ها…")
            if chat_id:
                await self.send_helper_tasks(
                    chat_id, callback.get("from") or {}, more=data == "h:more"
                )
            return
        if data.startswith("h:done:"):
            await self._answer(callback_id, "ثبت شد")
            if chat_id:
                await self._helper_done(
                    chat_id, callback.get("from") or {}, data.rsplit(":", 1)[-1]
                )
            return
        if data.startswith("co:"):
            await self._answer(callback_id, "🤝")
            if chat_id:
                await self._cooperation_action(
                    chat_id, callback.get("from") or {}, data
                )
            return
        if not self._allowed(user_id):
            await self._answer(callback_id, "⛔️ غیرمجاز")
            return

        action, _, raw_arg = (callback.get("data") or "").partition(":")
        if action == "arm":
            self.app.arm_first_run()
            self.app.live_confirmed = True
            await self._answer(callback_id, "✅ تأیید شد")
            if chat_id:
                await self.send_setup(chat_id)
            return
        if action == "m":
            await self._answer(callback_id, "انجام شد")
            if chat_id:
                await self._menu_action(chat_id, raw_arg)
            return

        if action == "route":
            parts = str(raw_arg or "").split(":")
            if len(parts) != 2 or not parts[0].isdigit():
                await self._answer(callback_id, "شناسه نامعتبر")
                return
            enable = parts[1] == "1"
            try:
                self.app.toggle_publish_route(
                    int(parts[0]), enable, actor=f"bot:{user_id}"
                )
            except (ValueError, TypeError) as exc:
                await self._answer(callback_id, str(exc)[:190], alert=True)
                return
            await self._answer(callback_id, "فعال شد" if enable else "غیرفعال شد")
            if chat_id:
                await self._send_routes(chat_id)
            return

        try:
            delivery_id = int(raw_arg)
        except ValueError:
            await self._answer(callback_id, "شناسه نامعتبر")
            return

        if action in {"unk_sent", "unk_resend", "unk_stop"}:
            mapping = {
                "unk_sent": ("confirmed_sent", "✔️ ثبت به عنوان منتشرشده"),
                "unk_resend": ("confirmed_not_sent", "🔁 بازگشت امن به صف"),
                "unk_stop": ("stop", "🛑 متوقف شد"),
            }
            decision, label = mapping[action]
            ok = self.app.resolve_unknown_delivery(delivery_id, decision)
            await self._answer(callback_id, label if ok else "تغییری اعمال نشد")
            if chat_id:
                await self.send_unknown(chat_id)
            return

        approve = action == "approve"
        ok = self.app.approve_delivery(delivery_id, approve=approve)
        await self._answer(
            callback_id,
            ("✅ تأیید شد" if approve else "⛔️ رد شد") if ok else "تغییری اعمال نشد",
        )
        if chat_id:
            await self.send_review(chat_id)

    async def _send_routes(self, chat_id) -> None:
        """Live route status plus a one-tap enable/disable switch per route."""
        text = self.app.publish_routes_text()
        engines = self.app.platform_health()
        if engines:
            text += "\n\n🔌 موتورها: " + " | ".join(
                f"{row['platform']} {'✅' if row['ok'] else '⛔️'}" for row in engines
            )
        keyboard: list[list[dict[str, str]]] = []
        for route in self.app.publish_routes_overview()[:12]:
            label = ("⏸ غیرفعال" if route["enabled"] else "▶️ فعال") + \
                f" #{route['id']} {route['title']}"
            keyboard.append(
                [{
                    "text": label[:60],
                    "callback_data": (
                        f"route:{route['id']}:{0 if route['enabled'] else 1}"
                    ),
                }]
            )
        keyboard.append([{"text": "⬅️ بازگشت به منو", "callback_data": "m:home"}])
        await self.send(chat_id, text, reply_markup={"inline_keyboard": keyboard})

    async def _send_topology(self, chat_id, kind: str) -> None:
        if kind == "sources":
            rows = self.app.sources_overview()
            lines = [f"📡 منابع ({len(rows)}):"]
            for row in rows:
                lines.append(
                    f"#{row['id']} | {row['platform']}:{row['external_id']} | "
                    f"{row['title']} | {row['permission_status']} | "
                    f"خواننده: ربات مدیر"
                )
        elif kind == "destinations":
            rows = self.app.destinations_overview()
            active = [row for row in rows if row["enabled"]]
            lines = [f"🎯 گروه‌های مقصد: {len(active)} فعال از {len(rows)}"]
            for row in active[:35]:
                lines.append(
                    f"#{row['id']} {row['title'] or row['external_id']} "
                    f"({row['account_label']})"
                )
            if len(active) > 35:
                lines.append(f"… و {len(active) - 35} گروه دیگر")
        else:
            rows = self.app.accounts_overview()
            lines = [f"👤 حساب‌ها ({len(rows)}):"]
            for row in rows:
                lines.append(
                    f"#{row['id']} | {row['platform']} | {row['label']} | {row['kind']}"
                )
        await self.send(chat_id, "\n".join(lines) if len(lines) > 1 else lines[0])

    async def send_setup(self, chat_id) -> None:
        """First-real-run readiness view (sources, destinations, approval)."""
        sources = self.app.sources_overview()
        destinations = self.app.destinations_overview()
        accounts = self.app.accounts_overview()
        armed = self.app.is_first_run_armed()
        lines = [
            "🚦 آماده‌سازی اولین اجرای واقعی",
            f"حالت: {'Mock (تمرینی)' if self.app.config.mock_mode else 'واقعی'}",
            f"تأیید شروع: {'✅ انجام شده' if armed else '⏳ در انتظار تأیید مدیر'}",
            f"منابع: {len(sources)} | مقاصد: {len(destinations)} | حساب‌ها: {len(accounts)}",
        ]
        if not sources:
            lines.append("⚠️ منبعی ثبت نشده: /addsource @channel [title]")
        if not destinations:
            lines.append("⚠️ مقصدی ثبت نشده: /adddest @group [title] (ربات مدیر)")
        unverified = [s for s in sources if s["permission_status"] != "permitted"]
        if unverified:
            ids = ", ".join(f"#{s['id']}" for s in unverified)
            lines.append(f"⚠️ منابع بدون دسترسی تأییدشده (جمع‌آوری نمی‌شوند): {ids}")
        lines.append("پیش از تأیید، با /dryrun خروجی آینده را ببینید.")
        keyboard = {
            "inline_keyboard": [
                [{"text": "✅ تأیید شروع فوروارد واقعی", "callback_data": "arm:confirm"}],
            ]
        }
        await self.send(chat_id, "\n".join(lines), reply_markup=keyboard)

    async def send_dryrun(self, chat_id, limit: int = 5) -> None:
        rows = self.app.preview_pending(limit)
        if not rows:
            await self.send(chat_id, "صف خالی است؛ پیش‌نمایشی برای نمایش نیست.")
            return
        lines = ["🧪 پیش‌نمایش ارسال (بدون تماس با شبکه):"]
        for row in rows:
            lines.append(f"#{row['message_id']} | {row['text']}")
            lines.append(
                f"   منبع: {row['source_ref'] or '—'} | "
                f"تحویل در انتظار: {row['pending_deliveries']}"
            )
            for item in row["destinations"][:5]:
                mode = (
                    "فوروارد"
                    if item["mode"] == "forward"
                    else f"کپی ({item['forward_block']})"
                )
                lines.append(f"   - {item['destination']} → {mode}")
        await self.send(chat_id, "\n".join(lines))

    async def _set_account_enabled(self, chat_id, user_id, argument: str, *,
                                   enabled: bool) -> None:
        try:
            account_id = int(argument.strip())
        except ValueError:
            await self.send(chat_id, "شناسه حساب معتبر نیست. مثال: /disableaccount 2")
            return
        ok = self.app.set_account_enabled(
            account_id, enabled, actor=f"panel:{user_id}"
        )
        if not ok:
            await self.send(chat_id, f"حسابی با شناسهٔ {account_id} پیدا نشد.")
            return
        await self.send(
            chat_id,
            f"حساب #{account_id} {'فعال' if enabled else 'غیرفعال'} شد.",
        )

    async def _add_source(self, chat_id, argument: str) -> None:
        parts = argument.split(maxsplit=1)
        if not parts:
            await self.send(chat_id, "مثال: /addsource @mychannel عنوان کانال")
            return
        # Verify real read access first; only an explicit live "permitted"
        # lets the collector poll this source. Everything else waits for the
        # manager instead of silently sitting unreadable in the queue.
        permission, reason = await self.app.verify_source_access(parts[0])
        try:
            source_id, created = self.app.create_source(
                parts[0],
                title=parts[1] if len(parts) > 1 else "",
                permission=permission,
            )
        except ValueError as exc:
            await self.send(chat_id, f"خطا: {redact_text(str(exc))}")
            return
        labels = {
            "permitted": "✅ دسترسی خواندن تأیید شد",
            "denied": "⛔️ دسترسی خواندن رد شد",
            "unknown": "⏳ دسترسی تأیید نشد",
        }
        lines = [
            f"{'✅ منبع ساخته شد' if created else 'ℹ️ منبع از قبل بود'}: #{source_id}",
            labels.get(permission, permission),
        ]
        if reason:
            lines.append(f"دلیل: {reason}")
        if permission != "permitted":
            lines.append(
                "منبع تا تأیید مدیر جمع‌آوری نمی‌شود. "
                f"تأیید: /approvesource {source_id}"
            )
        await self.send(chat_id, "\n".join(lines))

    async def _set_source_permission(self, chat_id, argument: str, *,
                                     approve: bool) -> None:
        try:
            source_id = int(argument.strip())
        except ValueError:
            await self.send(chat_id, "شناسه منبع معتبر نیست. مثال: /approvesource 3")
            return
        ok = self.app.approve_source(source_id, approve=approve)
        if not ok:
            await self.send(chat_id, f"منبعی با شناسهٔ {source_id} پیدا نشد.")
            return
        icon, word = ("✅", "تأیید") if approve else ("⛔️", "رد")
        await self.send(chat_id, f"{icon} دسترسی منبع #{source_id} {word} شد.")

    async def _add_destination(self, chat_id, argument: str) -> None:
        parts = argument.split(maxsplit=2)
        if not parts:
            await self.send(chat_id, "مثال: /adddest @mygroup عنوان گروه")
            return
        account_id = self.app.manager_bot_account_id()
        title = ""
        if len(parts) > 1 and parts[1].isdigit():
            account_id = int(parts[1])
            title = parts[2] if len(parts) > 2 else ""
        elif len(parts) > 1:
            title = " ".join(parts[1:])
        if account_id is None:
            bot_name = (self.app.config.telegram.bot_username or "").strip().lstrip("@")
            await self.send(
                chat_id,
                "ربات مدیر پیدا نشد؛ ابتدا توکن "
                + (f"@{bot_name} " if bot_name else "ربات مدیر ")
                + "را در صفحهٔ «ربات‌ها» ثبت کنید.",
            )
            return
        try:
            destination_id, created = self.app.create_destination(
                parts[0], account_id, title=title
            )
        except ValueError as exc:
            await self.send(chat_id, f"خطا: {redact_text(str(exc))}")
            return
        await self.send(
            chat_id,
            f"{'✅ مقصد ساخته شد' if created else 'ℹ️ مقصد از قبل بود'}: #{destination_id}",
        )

    async def _decide(self, chat_id, argument: str, approve: bool) -> None:
        try:
            delivery_id = int(argument)
        except ValueError:
            await self.send(chat_id, "شناسه تحویل معتبر نیست. مثال: /approve 12")
            return
        ok = self.app.approve_delivery(delivery_id, approve=approve)
        if ok:
            await self.send(
                chat_id,
                f"{'✅ تأیید و بازگردانده شد به صف' if approve else '⛔️ رد شد'}: {delivery_id}",
            )
        else:
            await self.send(chat_id, f"تغییری اعمال نشد: {delivery_id}")

    async def _send_user_help(self, chat_id: int | str) -> None:
        """Public /help: the practical guide and commands every user can run."""
        await self.send(
            chat_id,
            USER_HELP_TEXT,
            reply_markup={
                "inline_keyboard": [
                    [{"text": f"💬 پشتیبانی {SUPPORT_HANDLE}", "url": SUPPORT_URL}],
                ]
            },
        )

    async def _fallback_help(self, chat_id: int | str, text: str) -> None:
        """A stray plain message: say what the bot can do, then show the menu.

        Before this the owner's plain text («سلام»، «12345»، a long paragraph)
        was answered only with the admin panel heading, so nothing told the
        user what the bot expects or which commands exist.
        """
        value = " ".join(str(text or "").split())
        if GREETING_RE.match(value):
            head = (
                "👋 سلام! این ربات مدیریت سامانه فورواردر تلگرام است: "
                "خرید و تمدید اشتراک، اتصال ربات‌ها، مدیریت گروه‌های مقصد و "
                "شروع انتشار.\n\n"
                "از منوی زیر شروع کن یا دستور /help را بزن تا فهرست دستورها را ببینی."
            )
        else:
            snippet = value[:40] + ("…" if len(value) > 40 else "")
            head = (
                f"🤔 متوجه نشدم «{snippet}» به چه کاری مربوط است.\n"
                "این ربات برای مدیریت فوروارد تلگرام است؛ برای ادامه یکی از "
                "این کارها را انجام بده:\n"
                "• باز کردن داشبورد و دکمه‌های مدیریت: /start یا /menu\n"
                "• دیدن فهرست کامل دستورها: /help\n"
                "• وضعیت سامانه: /status\n"
                "• دانلود فایل از لینک: /dl <لینک>\n"
                "• توقف یا ادامهٔ ارسال: /pause یا /resume"
            )
        await self.send(chat_id, head)
        await self.control_panel.admin_home(chat_id)

    @staticmethod
    def _help() -> str:
        return (
            "📖 راهنمای ربات مدیریت فورواردر\n"
            "برای دیدن منوی دکمه‌ای /start یا /menu را بزن؛ هر کار اصلی را "
            "می‌توانی از دکمه‌های همان منو انجام دهی.\n"
            "دستورها:\n"
            "🪟 پنل شیشه‌ای فرماندهی MultiPlatformPublisher\n"
            "/menu — منوی دکمه‌ای کامل\n"
            "/panel — باز کردن پنل شیشه‌ای گرافیکی\n"
            "/status — وضعیت کلی و هشدارها\n"
            "/queue — وضعیت صف\n"
            "/review — تحویل‌های منتظر بررسی\n"
            "/unknown — تحویل‌های با نتیجه نامشخص\n"
            "/metrics — متریک‌های ۲۴ ساعت اخیر\n"
            "/capacity — تحلیل ظرفیت و گلوگاه\n"
            "/gaps — شکاف‌های منبع\n"
            "/backup — تهیه بکاپ رمزنگاری‌شده\n"
            "/sources /destinations /accounts — دیدن توپولوژی\n"
            "/disableaccount <id> / /enableaccount <id> — فعال/غیرفعال کردن حساب\n"
            "/addsource @channel [title] — افزودن کانال مبدأ (بررسی زندهٔ دسترسی)\n"
            "/approvesource <id> — تأیید دسترسی منبع پس از بررسی\n"
            "/denysource <id> — رد دسترسی منبع\n"
            "/adddest @group [title] — افزودن گروه مقصد با ربات مدیر\n"
            "/setup — آماده‌سازی اولین اجرای واقعی\n"
            "/dryrun — پیش‌نمایش ارسال‌های در انتظار\n"
            "/hub — مدیریت مرکز برند (رزومه، محصولات، سفارش‌ها)\n"
            "/dl <لینک> — دانلود و ارسال فایل هر لینک (اینستاگرام، یوتیوب، تیک‌تاک، فایل مستقیم)\n"
            "/mp3 <لینک> — فقط آهنگ/صدای همان لینک\n"
            "یا هر لینکی را بدون دستور بفرست؛ خودش دانلود و ارسال می‌شود.\n"
            "/arm و /disarm — تأیید/لغو شروع فوروارد واقعی\n"
            "/approve <id> — تأیید و بازگشت به صف\n"
            "/reject <id> — رد و توقف\n"
            "/pause — توقف سراسری\n"
            "/resume — از سرگیری"
        )

    def request_stop(self) -> None:
        # Polling is owned by BotUpdatePoller; kept for callers that stop the
        # panel together with the application.
        self._stop.set()
