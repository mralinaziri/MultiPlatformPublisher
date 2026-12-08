"""Role-based glass menus for the manager bot.

The bot used to answer ``/start`` with the owner menu for everyone and with a
plain "you are not an admin" line for everybody else. This module routes by
Telegram user id instead: owners (``telegram.admin_ids``) land on the control
panel, everybody else on the customer panel, and every screen is an inline
keyboard that edits the same message in place.

Security boundary: the ``adm:`` namespace is checked here, before any handler
runs, so a customer can never execute an owner action by replaying a callback
data string. The check uses the bot's owner list only (per-bot menu admins do
not gain control-panel access).
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from typing import Any

from ..ai.assistant import SUPPORT_HANDLE, SUPPORT_URL, AiSettingsError
from ..branding import DEFAULT_WELCOME
from ..customers.payments import STATUS_PENDING_PAYMENT, ReceiptPending
from ..customers.plans import duration_label, plan_emoji
from ..identity import person_label
from ..platforms.telegram_session import mask_phone

MAX_ROWS = 12
PROMPT_TTL_SECONDS = 600


def _forget_tunnel_job(jobs: set, task: "asyncio.Task") -> None:
    """Drop a finished tunnel task and log the error it died with."""
    jobs.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        log.warning("tunnel action failed: %s", error, exc_info=error)


def _tomans(value: int) -> str:
    return f"{int(value):,} تومان"


def _limit_label(value: int) -> str:
    """Daily cap for a screen: ``0`` means the owner removed the cap."""
    return f"{int(value):,}" if value else "بی‌سقف"


def _clip(text: str, limit: int = 3800) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


log = logging.getLogger(__name__)


class ControlPanel:
    """Renders and handles ``adm:``/``cust:`` callback screens."""

    def __init__(self, bot) -> None:
        self.bot = bot
        self.app = bot.app
        # user_id -> {"kind", "slot"/"code", "customer_id", "expires"}
        self._prompts: dict[str, dict[str, Any]] = {}
        # Admin account-login flows: user_id -> {account_id, phone, code, step}
        self._auth_flows: dict[str, dict[str, Any]] = {}
        # user_id -> last three chat messages (context memory for the assistant)
        self._history: dict[str, list[dict[str, str]]] = {}

    # ------------------------------------------------------------- primitives

    def _kb(self, rows: list[list[dict[str, Any]]]) -> dict[str, Any]:
        return {"inline_keyboard": rows}

    async def _show(
        self,
        chat_id: Any,
        message_id: Any,
        text: str,
        keyboard: dict[str, Any],
        parse_mode: str | None = None,
    ) -> None:
        """Edit the current screen; a missing/old message falls back to send."""
        if message_id:
            if parse_mode:
                edited = await self.bot.edit_message(
                    chat_id, int(message_id), text, keyboard, parse_mode=parse_mode
                )
            else:
                edited = await self.bot.edit_message(chat_id, int(message_id), text, keyboard)
            if edited:
                return
        if parse_mode:
            await self.bot.send(
                chat_id, text, reply_markup=keyboard, parse_mode=parse_mode
            )
        else:
            await self.bot.send(chat_id, text, reply_markup=keyboard)

    def is_admin(self, user_id: Any) -> bool:
        """Strict role check: the numeric Telegram id must be an owner id."""
        try:
            value = int(user_id)
        except (TypeError, ValueError):
            return False
        for admin_id in getattr(self.bot, "admin_ids", []) or []:
            try:
                if int(admin_id) == value:
                    return True
            except (TypeError, ValueError):
                continue
        return False

    def _customer_for(
        self, user_id: Any, user: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        """The customer of this Telegram id, created on first contact.

        There is no owner-side registration step: the first message from an
        unknown user creates a ``pending_payment`` customer, which the engine
        gate keeps closed until the receipt is approved and onboarding ends.
        """
        value = str(user_id or "").strip()
        if not value.isdigit():
            return None
        user = user or {}
        full_name = " ".join(
            part for part in (user.get("first_name"), user.get("last_name")) if part
        ).strip()
        try:
            return self.app.payments.ensure_customer(
                value,
                username=str(user.get("username") or ""),
                full_name=full_name,
            ) or None
        except Exception:  # noqa: BLE001 - a DB hiccup must not crash polling
            log.debug("_customer_for: ignored error", exc_info=True)
            return None

    def has_panel(self, user_id: Any) -> bool:
        """True when this id already has a forwarder panel worth returning to.

        A bare ``pending_payment`` row (someone who only peeked at the funnel
        once) is not a panel yet; a complete profile or a plan is. The check is
        read-only, so routing /start never registers a newcomer.
        """
        try:
            customer = self.app.payments.find_customer(str(user_id or "").strip())
        except Exception:  # noqa: BLE001 - no record means no panel
            log.debug("has_panel: ignored error", exc_info=True)
            return False
        if not customer:
            return False
        return bool(
            self._profile_complete(customer) or customer.get("plan_code")
        )

    # --------------------------------------------------------------- prompts

    def pending(self, user_id: Any) -> dict[str, Any] | None:
        key = str(user_id or "")
        item = self._prompts.get(key)
        if item is None:
            return None
        if float(item.get("expires") or 0) < time.monotonic():
            self._prompts.pop(key, None)
            return None
        return item

    def _remember(self, user_id: Any, **payload: Any) -> None:
        self._prompts[str(user_id or "")] = {
            **payload,
            "expires": time.monotonic() + PROMPT_TTL_SECONDS,
        }

    def clear(self, user_id: Any) -> None:
        self._prompts.pop(str(user_id or ""), None)

    async def handle_prompt(
        self, chat_id: Any, user_id: Any, text: str, message_id: Any = None
    ) -> bool:
        """Consume the one-line answer to a prompt. Returns True when handled."""
        item = self.pending(user_id)
        if item is None:
            return False
        value = (text or "").strip()
        if value.startswith("/"):
            self.clear(user_id)
            return False
        self.clear(user_id)
        if message_id:
            # The token/price line is sensitive or noise; do not keep it in chat.
            await self.bot.delete_message(chat_id, int(message_id))
        kind = item.get("kind")
        if kind == "bot_token":
            await self._submit_bot_token(chat_id, user_id, int(item["slot"]), value)
        elif kind == "plan_edit":
            await self._apply_plan_edit(chat_id, user_id, str(item["code"]), value)
        elif kind == "subbot_token":
            await self._create_sub_bot(chat_id, user_id, value)
        elif kind == "payment_settings":
            await self._apply_payment_settings(chat_id, value)
        elif kind == "source_channel":
            await self._apply_source_channel(chat_id, user_id, value)
        elif kind == "channel_ref":
            await self._apply_channel_ref(chat_id, value)
        elif kind in {"plan_price", "plan_days", "plan_quota"}:
            await self._apply_plan_field(
                chat_id, kind, str(item.get("code") or ""), value
            )
        elif kind == "customer_days":
            await self._apply_customer_days(
                chat_id, int(item.get("customer_id") or 0), value
            )
        elif kind == "identity_name":
            customer = self._customer_for(user_id)
            if customer is not None:
                self.app.customers.update_profile(
                    int(customer["id"]), full_name=value,
                    actor=f"customer:{user_id}",
                )
            await self._request_contact(chat_id)
        elif kind == "telegram_login_password":
            await self._submit_login_password(chat_id, user_id, value)
        elif kind == "telegram_login_phone":
            await self._start_login_phone(chat_id, user_id, value)
        elif kind == "customer_name":
            try:
                await asyncio.to_thread(
                    self.app.customers.set_display_name,
                    int(item.get("customer_id") or 0), value,
                    actor=f"manager:{user_id}",
                )
            except Exception as exc:  # noqa: BLE001 - shown to the owner
                await self.bot.send(chat_id, "⛔️ نام ذخیره نشد: " + str(exc)[:300])
                return
            await self._customer_detail(
                chat_id, None, str(item.get("customer_id") or "")
            )
        elif kind == "tunnel_config":
            await self._apply_tunnel_config(chat_id, value)
        elif kind in {
            "ai_key", "ai_url", "ai_model", "ai_prompt",
            "ai_limit_user", "ai_limit_chat", "ai_limit_token",
        }:
            await self._apply_ai_value(chat_id, user_id, kind, value)
        return True

    # ------------------------------------------------------------ entry points

    async def start(
        self, chat_id: Any, user_id: Any, *, message_id: Any = None,
        user: dict[str, Any] | None = None,
    ) -> None:
        if self.is_admin(user_id):
            await self.admin_home(chat_id, message_id=message_id)
            return
        customer = self._customer_for(user_id, user)
        if customer is None or not self._profile_complete(customer):
            # The greeting every sub-bot sends: one banner, one HTML text with
            # the links inside the text. A returning customer goes straight to
            # the panel, so /start never answers with two identical greetings.
            await self._welcome(chat_id)
        if customer is None:
            await self.customer_home(chat_id, user_id, message_id=message_id, user=user)
        elif not self._profile_complete(customer):
            await self._identity_gate(chat_id, user_id, message_id, customer)
        else:
            await self.customer_home(
                chat_id, user_id, message_id=message_id, user=user
            )

    async def _welcome(self, chat_id: Any) -> None:
        """The branded welcome, rendered by the same module the sub-bots use."""
        await self.bot.send_welcome(
            chat_id, DEFAULT_WELCOME, self._kb(self.WELCOME_BUTTONS)
        )

    # -------------------------------------------------------- customer identity

    # The greeting itself is the branded banner (``branding.DEFAULT_WELCOME``),
    # so these two lines are the only prompts the identity gate needs and the
    # privacy note is said once instead of on every screen.
    IDENTITY_ASK_NAME = "👋 برای شروع، نام و نام خانوادگی واقعی خود را بنویسید."
    IDENTITY_ASK_PHONE = (
        "📱 برای تکمیل ثبت‌نام، شمارهٔ تماس خود را با دکمهٔ زیر به اشتراک بگذارید.\n"
        "🔒 این اطلاعات فقط برای اطمینان از اینکه ربات نیستید و برای پشتیبانی "
        "بهتر دریافت و به‌صورت امن نگهداری می‌شود."
    )

    # The buttons under the greeting: the welcome text already carries the
    # channel and support links, so nothing here is a second copy of them.
    WELCOME_BUTTONS = [
        [{"text": "🚀 شروع و ورود به پنل", "callback_data": "cust:home"}],
        [{"text": f"💬 پشتیبانی {SUPPORT_HANDLE}", "url": SUPPORT_URL}],
    ]

    @staticmethod
    def _profile_complete(customer: dict[str, Any]) -> bool:
        name = str(customer.get("display_name") or "").strip()
        phone = str(customer.get("phone_number") or "").strip()
        placeholder = not name or name.startswith(("@", "کاربر "))
        return bool(phone and not placeholder)

    async def _identity_gate(
        self, chat_id: Any, user_id: Any, message_id: Any,
        customer: dict[str, Any],
    ) -> None:
        name = str(customer.get("display_name") or "").strip()
        needs_name = not name or name.startswith(("@", "کاربر "))
        if needs_name:
            self._remember(user_id, kind="identity_name")
            await self.bot.send(chat_id, self.IDENTITY_ASK_NAME)
            return
        await self._request_contact(chat_id)

    async def _request_contact(self, chat_id: Any) -> None:
        await self.bot.send(
            chat_id,
            self.IDENTITY_ASK_PHONE,
            reply_markup={
                "keyboard": [[{
                    "text": "📱 ارسال شمارهٔ تماس من",
                    "request_contact": True,
                }]],
                "resize_keyboard": True,
                "one_time_keyboard": True,
            },
        )

    async def handle_contact(
        self, chat_id: Any, user_id: Any, message: dict[str, Any]
    ) -> bool:
        contact = message.get("contact") or {}
        if not contact:
            return False
        if self.is_admin(user_id):
            return False
        owner_id = str(contact.get("user_id") or "")
        if owner_id and owner_id != str(user_id):
            await self.bot.send(
                chat_id, "⛔️ لطفاً فقط شمارهٔ تماس خودتان را با دکمهٔ رسمی ارسال کنید."
            )
            return True
        phone = str(contact.get("phone_number") or "").strip()
        if not phone:
            return True
        customer = self._customer_for(user_id, message.get("from") or {})
        if customer is None:
            return True
        self.app.customers.update_profile(
            int(customer["id"]), phone_number=phone, actor=f"customer:{user_id}"
        )
        await self.bot.send(
            chat_id,
            "✅ ثبت‌نام شما تکمیل شد. شمارهٔ تماس به صورت امن ذخیره شد.",
            reply_markup={"remove_keyboard": True},
        )
        await self.customer_home(chat_id, user_id)
        return True

    async def handle_callback(self, callback: dict[str, Any]) -> bool:
        data = str(callback.get("data") or "")
        if not data.startswith(("adm:", "cust:")):
            return False
        message = callback.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        message_id = message.get("message_id")
        user_id = (callback.get("from") or {}).get("id")
        callback_id = str(callback.get("id") or "")
        if data.startswith("adm:") and not self.is_admin(user_id):
            # Reject before any screen is rendered or any action can run.
            await self.bot._answer(callback_id, "⛔ دسترسی غیرمجاز", alert=True)
            return True
        await self.bot._answer(callback_id, "✅")
        try:
            if data.startswith("adm:"):
                await self._admin_route(chat_id, user_id, message_id, data[4:])
            else:
                await self._customer_route(chat_id, user_id, message_id, data[5:])
        except Exception as exc:  # noqa: BLE001 - a screen error must not kill polling
            from ..logging_setup import redact_text

            await self._show(
                chat_id, message_id,
                "⚠️ این صفحه باز نشد: " + redact_text(str(exc), max_len=300),
                self._kb([[{"text": "🔙 بازگشت", "callback_data": "cust:home" if data.startswith("cust:") else "adm:home"}]]),
            )
        return True

    # --------------------------------------------------------------- customer

    async def customer_home(
        self, chat_id: Any, user_id: Any, *, message_id: Any = None,
        user: dict[str, Any] | None = None,
    ) -> None:
        customer = self._customer_for(user_id, user)
        if customer is None:
            await self.bot.send(
                chat_id,
                "⚠️ ارتباط با دیتابیس برقرار نشد. لطفاً دوباره /start را بزنید.",
            )
            return
        state = self._funnel_state(customer)
        if not state["channel_ok"]:
            # Step 1: the mandatory channel is the only open door.
            await self._gate_channel(chat_id, user_id, message_id)
            return
        if not state["bots_ok"]:
            # Step 2: two verified bots before any price is shown.
            await self._onboarding_view(chat_id, user_id, message_id)
            return
        if not state["paid"]:
            # Step 3: plans, card-to-card payment and the receipt.
            await self._plans_view(
                chat_id, user_id, message_id, admin=False,
                welcome=str(customer.get("status")) == STATUS_PENDING_PAYMENT,
                name=customer.get("name") or "",
            )
            return
        if not state["source_ok"]:
            # Step 4: the paid subscriber registers the source channel.
            await self._source_view(chat_id, user_id, message_id, customer)
            return
        who = ""
        if customer is not None:
            who = (
                f"\nحساب: {customer['name'] or customer['code']} | "
                f"پلن: {customer.get('plan_code') or '—'}"
            )
        text = (
            "🛍 پنل کاربری مشتری\n"
            "به سرویس فوروارد تلگرام خوش آمدید.\n\n"
            "از دکمه‌های زیر تعرفه‌ها را ببینید، دو ربات خود را وصل کنید و "
            "وضعیت سهمیهٔ امروز را بخوانید."
            f"{who}"
        )
        policy = self._channel_policy()
        channel_row: list[dict[str, Any]] = []
        url = self._channel_url(policy)
        if url:
            channel_row.append({"text": "📢 عضویت در کانال رسمی", "url": url})
        channel_row.append({"text": "🔍 استعلام عضویت", "callback_data": "cust:channelcheck"})
        keyboard = self._kb([
            [{"text": "📦 مشاهده تعرفه‌ها و خرید اشتراک", "callback_data": "cust:plans"}],
            [{"text": "🤖 اتصال و مدیریت ۲ ربات اختصاصی", "callback_data": "cust:onb"}],
            channel_row,
            [{"text": "📊 گزارش مصرف و سهمیه امروز", "callback_data": "cust:usage"}],
            [{"text": "🤖 پشتیبانی و پاسخگویی هوشمند", "callback_data": "cust:ai"}],
            [{"text": "💬 ارتباط با پشتیبانی و راهنما", "callback_data": "cust:support"}],
            [{"text": "🌐 مرکز برند، رزومه و سفارش پروژه", "callback_data": "hub:home"}],
            [{"text": "🤝 همکاری با ما", "callback_data": "h:help"}],
        ])
        if getattr(self.app, "hub", None) is None:
            # The brand hub is optional; without it the row above leads nowhere.
            keyboard["inline_keyboard"] = [
                row for row in keyboard["inline_keyboard"]
                if all(button.get("callback_data") != "hub:home" for button in row)
            ]
        await self._show(chat_id, message_id, text, keyboard)

    def _funnel_state(self, customer: dict[str, Any]) -> dict[str, bool]:
        """Where this customer stands in the four-step funnel.

        A legacy owner-managed customer (``onboarding_required`` false) is not
        retro-locked: for them the first two steps count as satisfied.
        """
        required = bool(customer.get("onboarding_required"))
        try:
            row = self.app.onboarding.row(int(customer["id"]))
        except Exception:  # noqa: BLE001 - a missing checklist must not crash
            log.debug("_funnel_state: ignored error", exc_info=True)
            row = {}
        policy = self._channel_policy()
        channel_status = str(((row.get("channel") or {}).get("status")) or "")
        slot1 = str(((row.get("slot1") or {}).get("status")) or "")
        slot2 = str(((row.get("slot2") or {}).get("status")) or "")
        channel_ok = (
            not required
            or not policy.get("enabled")
            or channel_status == "verified"
        )
        bots_ok = not required or (slot1 == "verified" and slot2 == "verified")
        paid = (
            str(customer.get("status")) == "active"
            and bool(customer.get("plan_code"))
        )
        source_ok = (
            not required
            or str(customer.get("source_channel_status")) == "verified"
        )
        return {
            "channel_ok": bool(channel_ok),
            "bots_ok": bool(bots_ok),
            "paid": bool(paid),
            "source_ok": bool(source_ok),
        }

    def _funnel_for_user(self, user_id: Any) -> tuple[dict[str, Any] | None, dict[str, bool]]:
        customer = self._customer_for(user_id)
        if customer is None:
            return None, {}
        return customer, self._funnel_state(customer)

    async def _gate_channel(
        self, chat_id: Any, user_id: Any, message_id: Any
    ) -> None:
        """Step 1: channel membership first, everything else locked."""
        policy = self._channel_policy()
        url = self._channel_url(policy)
        if not policy.get("enabled"):
            await self._onboarding_view(chat_id, user_id, message_id)
            return
        rows: list[list[dict[str, Any]]] = []
        if url:
            rows.append([{"text": "📢 عضویت در کانال رسمی", "url": url}])
        rows.append([{"text": "🔍 استعلام عضویت", "callback_data": "cust:channelcheck"}])
        rows.append([{"text": "🤝 همکاری با ما", "callback_data": "h:help"}])
        text = (
            "1️⃣ مرحلهٔ اول: عضویت در کانال رسمی\n\n"
            "برای استفاده از سرویس، ابتدا عضو کانال رسمی ما شوید.\n"
            "پس از عضویت، دکمهٔ «🔍 استعلام عضویت» را بزنید تا مرحلهٔ بعد باز شود.\n\n"
            "🔒 مراحل بعدی تا تأیید عضویت قفل است."
        )
        await self._show(chat_id, message_id, text, self._kb(rows))

    async def _source_view(
        self, chat_id: Any, user_id: Any, message_id: Any,
        customer: dict[str, Any] | None = None,
    ) -> None:
        """Step 4: the paid subscriber registers the source channel."""
        customer = customer or self._customer_for(user_id)
        if customer is None:
            await self.customer_home(chat_id, user_id, message_id=message_id)
            return
        ref = customer.get("source_channel_ref") or ""
        note = ""
        if ref:
            note = (
                f"\nکانال ثبت‌شده: {ref}\n"
                f"وضعیت: {customer.get('source_channel_status') or '—'}\n"
            )
        text = (
            "4️⃣ مرحلهٔ آخر: تنظیم کانال مبدأ\n\n"
            "اشتراک شما فعال شد! اکنون یکی از ربات‌های خود را در کانال مبدأ "
            "(کانالی که می‌خواهید از آن فوروارد شود) ادمین کنید و شناسه یا "
            "آیدی کانال را همین‌جا بفرستید (مثل @mychannel یا -1001234567890).\n\n"
            "ربات ادمین‌بودن خود را با getChatMember بررسی می‌کند؛ فقط کانال "
            "تأییدشده ذخیره می‌شود."
            f"{note}"
        )
        self._remember(user_id, kind="source_channel")
        rows = [[{"text": "📥 ثبت شناسهٔ کانال مبدأ", "callback_data": "cust:source"}]]
        rows.append([{"text": "🔙 پنل من", "callback_data": "cust:home"}])
        await self._show(chat_id, message_id, text, self._kb(rows))

    async def _customer_route(
        self, chat_id: Any, user_id: Any, message_id: Any, action: str
    ) -> None:
        if action in {"", "home"}:
            await self.customer_home(chat_id, user_id, message_id=message_id)
            return
        if action in {"ai", "support"}:
            # Support is reachable at every step of the funnel, paid or not.
            if action == "ai":
                await self._ai_support_view(chat_id, message_id)
            else:
                await self._support_view(chat_id, user_id, message_id)
            return
        _customer, state = self._funnel_for_user(user_id)
        if not state:
            await self.customer_home(chat_id, user_id, message_id=message_id)
            return
        needs_paid_access = (
            action in {"plans"}
            or action.startswith(("plan:pay:", "plan:buy:", "plan:"))
        )
        if needs_paid_access and not (state["channel_ok"] and state["bots_ok"]):
            await self.customer_home(chat_id, user_id, message_id=message_id)
            return
        if action.startswith("onb") and not state["channel_ok"]:
            await self.customer_home(chat_id, user_id, message_id=message_id)
            return
        if action == "source" and not state["paid"]:
            await self.customer_home(chat_id, user_id, message_id=message_id)
            return
        if action == "plans":
            await self._plans_view(chat_id, user_id, message_id, admin=False)
        elif action == "source":
            await self._source_view(chat_id, user_id, message_id)
        elif action.startswith("plan:pay:"):
            await self._pay_plan(chat_id, user_id, message_id, action.split(":", 2)[2])
        elif action.startswith("plan:buy:"):
            await self._buy_plan(chat_id, user_id, message_id, action.split(":", 2)[2])
        elif action.startswith("plan:"):
            await self._plan_detail(chat_id, user_id, message_id, action.split(":", 1)[1], admin=False)
        elif action == "onb":
            await self._onboarding_view(chat_id, user_id, message_id)
        elif action.startswith("onb:slot:"):
            await self._ask_bot_token(chat_id, user_id, message_id, action.rsplit(":", 1)[1])
        elif action == "channelcheck":
            await self._check_channel(chat_id, user_id, message_id)
        elif action == "usage":
            await self._usage_view(chat_id, user_id, message_id)
        elif action == "support":
            await self._support_view(chat_id, user_id, message_id)
        else:
            await self.customer_home(chat_id, user_id, message_id=message_id)

    async def _plans_view(
        self, chat_id: Any, user_id: Any, message_id: Any, *, admin: bool,
        welcome: bool = False, name: str = "",
    ) -> None:
        plans = self.app.plans.list_plans(include_inactive=admin)
        if not admin:
            plans = [plan for plan in plans if plan.get("active")]
        rows: list[list[dict[str, Any]]] = []
        catalog: list[str] = []
        for plan in plans[:MAX_ROWS]:
            duration = duration_label(plan.get("duration_days") or 0)
            label = f"{plan_emoji(plan['code'])} {plan['name']}"
            if duration:
                label += f" - {duration}"
            if not plan.get("active"):
                label = "⛔️ " + label
            rows.append([{
                "text": label[:64],
                "callback_data": ("adm:" if admin else "cust:") + f"plan:{plan['code']}",
            }])
            # The price and the group ceiling live in the message, so the
            # buttons stay short enough for Telegram (64 chars).
            catalog.append(
                f"• {plan['name']} — گروه: {plan.get('group_limit_fa')}"
                f" — {_tomans(plan.get('price_toman') or 0)}"
            )
        if not plans:
            rows.append([{"text": "هنوز تعرفه‌ای تعریف نشده است", "callback_data": "adm:plans" if admin else "cust:plans"}])
        back = "adm:home" if admin else "cust:home"
        rows.append([{"text": "🔙 بازگشت به منوی اصلی", "callback_data": back}])
        if not admin:
            rows.append([{"text": "🤝 همکاری با ما", "callback_data": "h:help"}])
        if welcome:
            text = (
                (f"🎉 خوش آمدید {name}!\n" if name else "🎉 خوش آمدید!\n")
                + "به سرویس فوروارد تلگرام خوش آمدید.\n\n"
                "📦 بسته‌ها و تعرفه‌ها\n"
                "برای شروع، یکی از بسته‌های زیر را انتخاب کنید؛ "
                "پس از انتخاب، مشخصات کارت و مبلغ نمایش داده می‌شود."
            )
        else:
            text = (
                "📦 بسته‌ها و تعرفه‌ها\n"
                + ("همهٔ پلن‌ها (فعال و غیرفعال):" if admin else "پلن‌های فعال:")
            )
        if catalog:
            text += "\n\n" + "\n".join(catalog) + "\n\n"
        text += "روی هر پلن بزنید تا جزئیات کامل باز شود."
        await self._show(chat_id, message_id, text, self._kb(rows))

    def _plan_text(self, plan: dict[str, Any], *, admin: bool) -> str:
        limit = plan.get("group_limit_fa") or "بدون سقف"
        days = int(plan.get("duration_days") or 0)
        duration = duration_label(days)
        lines = [
            f"📦 {plan['name']}",
            f"کد: {plan['code']}",
            f"قیمت: {_tomans(plan.get('price_toman') or 0)}",
            f"مدت اعتبار: {days} روز" + (f" — {duration}" if duration else ""),
            f"سقف گروه مجاز: {limit}",
            f"سهمیهٔ روزانه: {plan.get('daily_quota') or 0} پیام",
            f"وضعیت: {'فعال ✅' if plan.get('active') else 'غیرفعال ⛔️'}",
        ]
        if plan.get("note"):
            lines.append(f"توضیح: {plan['note']}")
        if admin:
            lines.append("\nمدیر می‌تواند قیمت/سهمیه را ویرایش یا پلن را غیرفعال کند.")
        else:
            lines.append(
                "\nبرای خرید، روی «💳 پرداخت کارت‌به‌کارت» بزنید، مبلغ را واریز "
                "کنید و تصویر رسید را همین‌جا بفرستید."
            )
        return "\n".join(lines)

    async def _plan_detail(
        self, chat_id: Any, user_id: Any, message_id: Any, code: str, *, admin: bool
    ) -> None:
        plan = self.app.plans.get(code)
        back = "adm:plans" if admin else "cust:plans"
        if plan is None:
            await self._show(
                chat_id, message_id, "⛔️ این پلن پیدا نشد.",
                self._kb([[{"text": "🔙 بازگشت به لیست پلن‌ها", "callback_data": back}]]),
            )
            return
        if admin:
            actions = [
                [
                    {"text": "✏️ ویرایش قیمت", "callback_data": f"adm:plan:price:{plan['code']}"},
                    {"text": "⏱ ویرایش مدت اعتبار", "callback_data": f"adm:plan:days:{plan['code']}"},
                ],
                [
                    {"text": "📊 ویرایش سهمیه روزانه", "callback_data": f"adm:plan:quota:{plan['code']}"},
                    {"text": "🎯 ویرایش سقف گروه", "callback_data": f"adm:plan:edit:{plan['code']}"},
                ],
                [{
                    "text": "✅ فعال‌سازی پلن" if not plan.get("active") else "⛔️ غیرفعال‌سازی پلن",
                    "callback_data": f"adm:plan:{'on' if not plan.get('active') else 'off'}:{plan['code']}",
                }],
            ]
        else:
            actions = [[{
                "text": "💳 پرداخت کارت‌به‌کارت",
                "callback_data": f"cust:plan:pay:{plan['code']}",
            }]]
        actions.append([{"text": "🔙 بازگشت به لیست پلن‌ها", "callback_data": back}])
        await self._show(chat_id, message_id, self._plan_text(plan, admin=admin), self._kb(actions))

    async def _buy_plan(
        self, chat_id: Any, user_id: Any, message_id: Any, code: str
    ) -> None:
        plan = self.app.plans.get(code)
        customer = self._customer_for(user_id)
        back = [[{"text": "🔙 بازگشت به لیست پلن‌ها", "callback_data": "cust:plans"}]]
        if plan is None or not plan.get("active"):
            await self._show(chat_id, message_id, "⛔️ این پلن در دسترس نیست.", self._kb(back))
            return
        if customer is None:
            await self.customer_home(chat_id, user_id, message_id=message_id)
            return
        price = int(plan.get("price_toman") or 0)
        balance = int(customer.get("balance") or 0)
        if price and balance < price:
            await self._show(
                chat_id, message_id,
                f"💳 اعتبار کافی نیست.\nقیمت پلن: {_tomans(price)}\n"
                f"اعتبار فعلی: {_tomans(balance)}\n\n"
                "برای افزایش اعتبار با پشتیبانی تماس بگیرید.",
                self._kb(back),
            )
            return
        try:
            if price:
                await asyncio.to_thread(
                    self.app.customers.adjust_credits,
                    int(customer["id"]), -price, f"خرید پلن {plan['name']}",
                    actor=f"customer:{user_id}",
                )
            await asyncio.to_thread(
                self.app.customers.change_subscription_plan,
                int(customer["id"]), plan["code"], actor=f"customer:{user_id}",
            )
            days = int(plan.get("duration_days") or 0)
            if days:
                await asyncio.to_thread(
                    self.app.customers.extend_subscription,
                    int(customer["id"]), days, actor=f"customer:{user_id}",
                )
        except Exception as exc:  # noqa: BLE001 - reported to the customer
            from ..logging_setup import redact_text

            await self._show(
                chat_id, message_id,
                "⚠️ فعال‌سازی انجام نشد: " + redact_text(str(exc), max_len=300),
                self._kb(back),
            )
            return
        remaining = balance - price
        await self._show(
            chat_id, message_id,
            f"✅ پلن «{plan['name']}» برای حساب شما فعال شد.\n"
            f"سقف گروه: {plan.get('group_limit_fa')}\n"
            f"سهمیهٔ روزانه: {plan.get('daily_quota') or 0} پیام\n"
            f"اعتبار باقی‌مانده: {_tomans(remaining)}",
            self._kb([[{"text": "🔙 بازگشت به پنل", "callback_data": "cust:home"}]]),
        )

    async def _pay_plan(
        self, chat_id: Any, user_id: Any, message_id: Any, code: str
    ) -> None:
        """Card-to-card screen and the start of the receipt state."""
        plan = self.app.plans.get(code)
        customer = self._customer_for(user_id)
        back = [[{"text": "🔙 بازگشت به لیست پلن‌ها", "callback_data": "cust:plans"}]]
        if plan is None or not plan.get("active") or customer is None:
            await self._show(
                chat_id, message_id, "⛔️ این پلن در دسترس نیست.", self._kb(back)
            )
            return
        waiting = await asyncio.to_thread(
            self.app.payments.pending_for_customer, int(customer["id"])
        )
        if waiting:
            await self._show(
                chat_id, message_id,
                f"⏳ رسید #{waiting['id']} شما هنوز در صف بررسی است.\n"
                "به محض تایید مدیر، اشتراک شما فعال و به شما اطلاع داده می‌شود.",
                self._kb(back),
            )
            return
        settings = await asyncio.to_thread(self.app.payments.settings)
        price = int(plan.get("price_toman") or 0)
        lines = [
            f"💳 پرداخت کارت‌به‌کارت — {html.escape(str(plan['name']))}",
            f"مبلغ قابل واریز: {_tomans(price)}",
            "",
        ]
        if settings.get("card_number"):
            # One LTR run, monospace and tap-to-copy: grouped digits would be
            # re-ordered visually by the RTL bidi algorithm of the chat.
            lines += [
                "شماره کارت (برای کپی روی آن بزنید):",
                f"<code>{html.escape(str(settings['card_number']))}</code>",
                f"صاحب حساب: {html.escape(str(settings.get('card_owner') or '—'))}",
                "",
            ]
        else:
            lines += [
                (
                    "⚠️ اطلاعات کارت هنوز توسط مدیر تنظیم نشده است؛ "
                    "برای هماهنگی با پشتیبانی تماس بگیرید."
                ),
                "",
            ]
        if settings.get("instructions"):
            lines += [html.escape(str(settings["instructions"])), ""]
        days = int(plan.get("duration_days") or 0)
        duration = duration_label(days)
        lines += [
            f"مدت اشتراک: {days} روز" + (f" ({duration})" if duration else "")
            + f" | سهمیهٔ روزانه: {plan.get('daily_quota') or 0} پیام",
            "",
            "📸 پس از واریز، تصویر رسید را همین‌جا بفرستید.",
            "رسید شما پس از تایید مدیر، اشتراک را فعال می‌کند.",
        ]
        # The next photo from this chat is the receipt for this plan.
        self._remember(user_id, kind="receipt", plan_code=plan["code"], amount=price)
        keyboard = back + [
            [{"text": "📦 بسته‌ها و تعرفه‌ها", "callback_data": "cust:plans"}],
        ]
        await self._show(
            chat_id, message_id, "\n".join(lines), self._kb(keyboard),
            parse_mode="HTML",
        )

    async def handle_receipt(
        self, chat_id: Any, user_id: Any, message: dict[str, Any]
    ) -> bool:
        """Store a receipt picture while the payment state is waiting for it."""
        if self.is_admin(user_id):
            return False
        extract = getattr(self.bot, "_receipt_payload", None)
        if extract is None:
            return False
        file_id, file_unique_id = extract(message)
        if not file_id:
            return False
        item = self.pending(user_id)
        if not item or item.get("kind") != "receipt":
            await self.bot.send(
                chat_id,
                "📦 برای ارسال رسید، ابتدا یک بسته را انتخاب کنید و دکمهٔ "
                "«💳 پرداخت کارت‌به‌کارت» را بزنید.",
                reply_markup=self._kb([[{
                    "text": "📦 بسته‌ها و تعرفه‌ها", "callback_data": "cust:plans",
                }]]),
            )
            return True
        customer = self._customer_for(user_id)
        if customer is None:
            return True
        sender = message.get("from") or {}
        full_name = " ".join(
            part for part in (sender.get("first_name"), sender.get("last_name")) if part
        ).strip()
        saved_path = ""
        try:
            saved_path = await asyncio.to_thread(
                self.bot.save_file,
                file_id,
                self.app.config.data_dir / "receipts",
                f"receipt-{int(time.time())}-{user_id}",
            )
        except Exception:  # noqa: BLE001 - the DB record keeps the file_id
            log.debug("handle_receipt: ignored error", exc_info=True)
            saved_path = ""
        try:
            receipt = await asyncio.to_thread(
                self.app.payments.create_receipt,
                int(customer["id"]),
                str(item.get("plan_code") or ""),
                int(item.get("amount") or 0),
                file_id=file_id,
                file_unique_id=file_unique_id,
                file_path=saved_path,
                chat_id=chat_id,
                message_id=message.get("message_id") or "",
                telegram_user_id=str(user_id),
                telegram_username=str(sender.get("username") or ""),
                full_name=full_name,
                actor=f"customer:{user_id}",
            )
        except ReceiptPending:
            self.clear(user_id)
            await self.bot.send(
                chat_id,
                "⏳ یک رسید از شما در صف بررسی است؛ تا تعیین وضعیت آن، "
                "رسید جدید ارسال نکنید.",
                reply_markup=self._kb([[{
                    "text": "🔙 پنل من", "callback_data": "cust:home",
                }]]),
            )
            return True
        except Exception as exc:  # noqa: BLE001 - reported to the customer
            from ..logging_setup import redact_text

            self.clear(user_id)
            await self.bot.send(
                chat_id,
                "⚠️ ثبت رسید انجام نشد: " + redact_text(str(exc), max_len=300),
                reply_markup=self._kb([[{
                    "text": "🔁 تلاش دوباره", "callback_data": "cust:plans",
                }]]),
            )
            return True
        self.clear(user_id)
        await self.bot.send(
            chat_id,
            "📸 رسید شما با موفقیت دریافت شد و در صف بررسی مدیر قرار گرفت. "
            "به محض تایید، اشتراک شما فعال خواهد شد.",
            reply_markup=self._kb([[{
                "text": "🔙 پنل من", "callback_data": "cust:home",
            }]]),
        )
        await self._notify_admins(receipt)
        return True

    async def _notify_admins(self, receipt: dict[str, Any]) -> None:
        """Send the review card (picture + facts + two buttons) to every owner."""
        admins = sorted(int(value) for value in getattr(self.bot, "admin_ids", []) or [])
        if not admins:
            return
        submitted = receipt.get("submitted_at")
        stamp = submitted.strftime("%Y-%m-%d %H:%M") if submitted else "—"
        username = str(receipt.get("telegram_username") or "")
        caption = (
            "🧾 رسید پرداخت جدید\n"
            f"👤 {receipt.get('full_name') or '—'}\n"
            f"یوزرنیم: {'@' + username if username else '—'}\n"
            f"شناسه عددی: {receipt.get('telegram_user_id') or '—'}\n"
            f"پلن: {receipt.get('plan_name') or '—'} | "
            f"مبلغ: {_tomans(receipt.get('amount_toman') or 0)}\n"
            f"تاریخ ارسال: {stamp}\n"
            f"وضعیت: در انتظار بررسی"
        )
        keyboard = self._kb([[
            {
                "text": "✅ تایید و فعال‌سازی فوری",
                "callback_data": f"adm:pay:ok:{receipt['id']}",
            },
            {
                "text": "❌ رد فیش",
                "callback_data": f"adm:pay:no:{receipt['id']}",
            },
        ]])
        for index, admin_id in enumerate(admins):
            message_id = None
            if receipt.get("file_id"):
                message_id = await self.bot.send_photo(
                    admin_id, str(receipt["file_id"]), caption, keyboard
                )
            if not message_id:
                message_id = await self.bot.send(admin_id, caption, keyboard)
            if index == 0 and message_id:
                try:
                    await asyncio.to_thread(
                        self.app.payments.mark_admin_message,
                        int(receipt["id"]), admin_id, message_id,
                    )
                except Exception:
                    log.debug("could not remember the receipt card", exc_info=True)

    async def _onboarding_view(self, chat_id: Any, user_id: Any, message_id: Any) -> None:
        customer = self._customer_for(user_id)
        if customer is None:
            await self.customer_home(chat_id, user_id, message_id=message_id)
            return
        row = await asyncio.to_thread(self.app.onboarding.row, int(customer["id"]))
        slots = [row.get("slot1") or {}, row.get("slot2") or {}]
        lines = ["🤖 اتصال و مدیریت ۲ ربات اختصاصی", ""]
        rows: list[list[dict[str, Any]]] = []
        for slot in slots:
            number = int(slot.get("slot") or 0)
            ok = str(slot.get("status")) == "verified"
            mark = "🟢" if ok else "🔴"
            name = slot.get("username") or "خالی"
            lines.append(f"{mark} اسلات {number}: @{name} — {slot.get('status_fa') or slot.get('status')}")
            rows.append([{
                "text": f"{mark} اسلات {number}: " + (f"@{name}" if slot.get("username") else "توکن بده"),
                "callback_data": f"cust:onb:slot:{number}",
            }])
        lines.append("\nبرای ثبت یا تعویض، روی اسلات بزنید و توکن BotFather را بفرستید.")
        rows.append([{"text": "🤝 همکاری با ما", "callback_data": "h:help"}])
        rows.append([{"text": "🔙 بازگشت", "callback_data": "cust:home"}])
        await self._show(chat_id, message_id, "\n".join(lines), self._kb(rows))

    async def _ask_bot_token(
        self, chat_id: Any, user_id: Any, message_id: Any, slot: str
    ) -> None:
        customer = self._customer_for(user_id)
        if customer is None:
            await self.customer_home(chat_id, user_id, message_id=message_id)
            return
        try:
            number = int(slot)
        except (TypeError, ValueError):
            number = 1
        self._remember(user_id, kind="bot_token", slot=number)
        await self._show(
            chat_id,
            message_id,
            f"🤖 اسلات {number}\n"
            "توکن ربات را که از @BotFather گرفته‌اید در یک پیام بفرستید.\n"
            "توکن فقط برای دریافت getMe استفاده و سپس پیام شما حذف می‌شود.",
            self._kb([[{"text": "🔙 انصراف", "callback_data": "cust:onb"}]]),
        )

    async def _submit_bot_token(
        self, chat_id: Any, user_id: Any, slot: int, token: str
    ) -> None:
        customer = self._customer_for(user_id)
        if customer is None:
            await self.bot.send(chat_id, "⚠️ حساب مشتری پیدا نشد.")
            return
        customer_id = int(customer["id"])
        try:
            await asyncio.to_thread(
                self.app.onboarding.record_consent, customer_id,
                actor=f"customer:{user_id}", consent=True,
            )
            result = await asyncio.to_thread(
                self.app.onboarding.submit_bot, customer_id, slot, token,
                actor=f"customer:{user_id}",
            )
        except Exception as exc:  # noqa: BLE001 - token errors are user-facing
            from ..logging_setup import redact_text

            await self.bot.send(
                chat_id, "⛔️ ثبت ربات انجام نشد: " + redact_text(str(exc), max_len=300)
            )
            return
        verified = str(result.get("state") or "") == "verified"
        if verified:
            await self.bot.send(
                chat_id,
                "✅ هر دو ربات تأیید شدند.\n"
                "3️⃣ مرحلهٔ سوم: بستهٔ مورد نظر را انتخاب کنید و رسید پرداخت را بفرستید.",
                reply_markup=self._kb([[{
                    "text": "📦 مشاهدهٔ بسته‌ها و تعرفه‌ها", "callback_data": "cust:plans",
                }]]),
            )
            return
        await self.bot.send(
            chat_id,
            f"✅ توکن اسلات {slot} ثبت شد.\nبرای تکمیل، ربات دوم را هم وصل کنید.",
            reply_markup=self._kb([[{"text": "🤖 بازگشت به ربات‌ها", "callback_data": "cust:onb"}]]),
        )

    async def _check_channel(self, chat_id: Any, user_id: Any, message_id: Any) -> None:
        customer = self._customer_for(user_id)
        if customer is None:
            await self.customer_home(chat_id, user_id, message_id=message_id)
            return
        result = await asyncio.to_thread(
            self.app.onboarding.check_channel, int(customer["id"]),
            actor=f"customer:{user_id}",
        )
        channel = result.get("channel") or {}
        verified = str(channel.get("status")) == "verified"
        if verified:
            text = (
                "🟢 عضویت شما در کانال رسمی تأیید شد.\n"
                "2️⃣ مرحلهٔ دوم: دو ربات اختصاصی خود را وصل کنید."
            )
        else:
            text = "🔴 عضویت تأیید نشد:\n" + (channel.get("error") or "عضو کانال نیستید.")
        rows = [[{"text": "🔍 استعلام دوباره", "callback_data": "cust:channelcheck"}]]
        url = self._channel_url(self._channel_policy())
        if url:
            rows.insert(0, [{"text": "📢 عضویت در کانال", "url": url}])
        if verified:
            rows.insert(0, [{"text": "➡️ ادامه: اتصال ۲ ربات", "callback_data": "cust:onb"}])
        rows.append([{"text": "🔙 بازگشت", "callback_data": "cust:home"}])
        await self._show(chat_id, message_id, text, self._kb(rows))

    async def _usage_view(self, chat_id: Any, user_id: Any, message_id: Any) -> None:
        customer = self._customer_for(user_id)
        if customer is None:
            await self.customer_home(chat_id, user_id, message_id=message_id)
            return
        overview = self.app.customers.overview(int(customer["id"])) or customer
        remaining = overview.get("remaining_daily_quota")
        text = (
            "📊 گزارش مصرف\n"
            f"پلن: {overview.get('plan_code') or '—'}\n"
            f"گروه‌های انتخاب‌شده: {overview.get('selected_groups', 0)} از "
            f"{overview.get('max_destinations') or 'بی‌سقف'}\n"
            f"سهمیهٔ روزانه: {overview.get('daily_quota') or 0} | "
            f"امروز: {overview.get('daily_sent_count') or 0}\n"
            f"باقی‌ماندهٔ امروز: {remaining if remaining is not None else '—'}\n"
            f"کل ارسال: {overview.get('total_sent_count') or 0}\n"
            f"اعتبار: {_tomans(overview.get('credit_balance') or 0)}"
        )
        rows = [[{"text": "🔄 بروزرسانی", "callback_data": "cust:usage"}]]
        rows.append([{"text": "🔙 بازگشت", "callback_data": "cust:home"}])
        await self._show(chat_id, message_id, text, self._kb(rows))

    async def _support_view(self, chat_id: Any, user_id: Any, message_id: Any) -> None:
        await self._show(
            chat_id, message_id,
            "💬 پشتیبانی و راهنما\n"
            "برای خرید، افزایش اعتبار یا رفع مشکل، پیام خود را همین‌جا بفرستید؛ "
            "مدیر در اولین فرصت پاسخ می‌دهد.\n\n"
            "راهنما: پس از خرید پلن، از بخش «اتصال ۲ ربات» توکن‌های BotFather را ثبت کنید.",
            self._kb([
                [{"text": "🤖 پرسش از دستیار هوشمند", "callback_data": "cust:ai"}],
                [{
                    "text": f"💬 ارتباط با پشتیبان انسانی: {SUPPORT_HANDLE}",
                    "url": SUPPORT_URL,
                }],
                [{"text": "🔙 بازگشت", "callback_data": "cust:home"}],
            ]),
        )

    async def _ai_support_view(self, chat_id: Any, message_id: Any) -> None:
        settings = self.app.ai_assistant.public()
        if settings["enabled"] and settings["api_key_present"]:
            text = (
                "🤖 پشتیبانی و پاسخگویی هوشمند\n"
                "سؤالت را همین‌جا بنویس؛ دستیار سامانه بلافاصله پاسخ می‌دهد.\n\n"
                f"مدل فعال: {settings['model_name']}\n"
                "برای موضوع مالی یا حساب، همان اول با پشتیبان انسانی در تماس باش."
            )
        else:
            text = (
                "🤖 پشتیبانی هوشمند فعلاً غیرفعال است.\n"
                f"لطفاً مستقیم به پشتیبان انسانی پیام بده: {SUPPORT_HANDLE}"
            )
        await self._show(
            chat_id, message_id, text,
            self._kb([
                [{
                    "text": f"💬 ارتباط با پشتیبان انسانی: {SUPPORT_HANDLE}",
                    "url": SUPPORT_URL,
                }],
                [{"text": "🔙 بازگشت", "callback_data": "cust:home"}],
            ]),
        )

    async def customer_message(
        self, chat_id: Any, user_id: Any, text: str, *,
        user: dict[str, Any] | None = None,
    ) -> bool:
        """Free text from a customer: assistant answer or the normal panel.

        Returning True means the message was consumed here and the polling
        loop must not render the customer home again.
        """
        value = (text or "").strip()
        if not value or value.startswith("/"):
            await self.customer_home(chat_id, user_id, user=user)
            return True
        # One shared flow with the sub-bots: same gate, caps, prompt, wording.
        flow = getattr(self.app, "ai_support", None)
        if flow is None or not flow.enabled():
            await self.customer_home(chat_id, user_id, user=user)
            return True

        typing = getattr(self.bot, "send_typing", None)
        if typing is not None:
            await typing(chat_id)
        key = str(user_id or "")
        history = list(self._history.get(key, []))
        reply = await flow.ask(user_id, chat_id, value, history=history)
        if reply.ok:
            self._history[key] = flow.remember(history, value, reply.answer_text)
        await self.bot.send(chat_id, reply.text, reply_markup=reply.markup)
        return True

    # --------------------------------------------------------------- ai admin

    async def _ai_view(
        self, chat_id: Any, message_id: Any, *, note: str = ""
    ) -> None:
        settings = self.app.ai_assistant.public()
        status = "🟢 فعال" if settings["enabled"] else "🔴 غیرفعال"
        key_line = (
            f"ثبت‌شده ({settings['api_key_masked']})"
            if settings["api_key_present"] else "ثبت نشده"
        )
        route = (
            f"تونل محلی ({settings['proxy_url']})"
            if settings["proxy_active"] else "اتصال مستقیم"
        )
        limits = settings["limits"]
        text = (
            "🤖 تنظیمات هوش مصنوعی — دستیار پشتیبانی\n\n"
            f"وضعیت: {status}\n"
            f"مدل فعال: {settings['model_name']}\n"
            f"Base URL: {settings['base_url']}\n"
            f"مسیر شبکه: {route}\n"
            f"کلید API: {key_line}\n"
            f"کلید تنظیمات: {settings['settings_key']}\n\n"
            "📉 سقف مصرف روزانه (۰ = بی‌سقف):\n"
            f"هر کاربر: {_limit_label(limits['user'])} درخواست | "
            f"هر چت: {_limit_label(limits['chat'])} درخواست | "
            f"توکن کاربر: {_limit_label(limits['tokens'])}\n"
            f"{self._ai_usage_line()}\n\n"
            f"راهنمای سیستم: {settings['system_prompt_preview']}…"
        )
        if note:
            text += "\n\n" + note
        rows = [
            [{
                "text": "🔴 غیرفعال کردن" if settings["enabled"] else "🟢 فعال کردن",
                "callback_data": "adm:ai:toggle",
            }],
            [{"text": "✏️ تغییر API Key", "callback_data": "adm:ai:key"}],
            [{"text": "🌐 تغییر Base URL", "callback_data": "adm:ai:url"}],
            [{"text": "🧠 تغییر نام مدل", "callback_data": "adm:ai:model"}],
            [{
                "text": "📝 راهنمای سیستم (System Prompt)",
                "callback_data": "adm:ai:prompt",
            }],
            [
                {"text": "👤 سقف هر کاربر", "callback_data": "adm:ai:limit:user"},
                {"text": "👥 سقف هر چت", "callback_data": "adm:ai:limit:chat"},
            ],
            [{"text": "🔤 سقف توکن روزانه", "callback_data": "adm:ai:limit:token"}],
            [{"text": "🧪 تست اتصال و پاسخگویی", "callback_data": "adm:ai:test"}],
            [{"text": "🔙 بازگشت", "callback_data": "adm:home"}],
        ]
        await self._show(chat_id, message_id, text, self._kb(rows))

    def _ai_usage_line(self) -> str:
        """Today's assistant spend (all customers), for the owner panel."""
        quota = getattr(self.app, "ai_quota", None)
        if quota is None:  # pragma: no cover - older wiring
            return "مصرف امروز: —"
        try:
            snap = quota.snapshot()
        except Exception:  # noqa: BLE001 - a count never blocks the panel
            log.debug("_ai_usage_line: ignored error", exc_info=True)
            return "مصرف امروز: —"
        return (
            f"مصرف امروز: {snap['requests']} درخواست، {snap['tokens']} توکن، "
            f"{snap['blocked']} مسدود ({snap['users']} کاربر)"
        )

    async def _ai_toggle(self, chat_id: Any, message_id: Any) -> None:
        settings = self.app.ai_assistant.public()
        if not settings["enabled"] and not settings["api_key_present"]:
            await self._ai_view(
                chat_id, message_id,
                note="⚠️ اول کلید API را ثبت کن؛ فعال‌سازی بدون کلید بی‌فایده است.",
            )
            return
        try:
            updated = self.app.ai_assistant.set_enabled(
                not settings["enabled"], actor="bot:admin"
            )
        except AiSettingsError as exc:
            await self._ai_view(chat_id, message_id, note=f"⚠️ {exc}")
            return
        await self._ai_view(
            chat_id, message_id,
            note="✅ دستیار فعال شد." if updated["enabled"] else "✅ دستیار غیرفعال شد.",
        )

    async def _ask_ai_field(
        self, chat_id: Any, user_id: Any, message_id: Any, kind: str,
        label: str, hint: str,
    ) -> None:
        self._remember(user_id, kind=kind)
        await self._show(
            chat_id, message_id,
            f"{label}\n{hint}\n\n"
            "مقدار را در یک پیام بفرست؛ پیام حاوی مقدار، بلافاصله از چت حذف می‌شود.",
            self._kb([[{"text": "🔙 انصراف", "callback_data": "adm:ai"}]]),
        )

    async def _apply_ai_value(
        self, chat_id: Any, user_id: Any, kind: str, value: str
    ) -> None:
        service = self.app.ai_assistant
        actor = f"bot:{user_id}"
        try:
            if kind == "ai_key":
                service.set_api_key(value, actor=actor)
            elif kind == "ai_url":
                service.set_base_url(value, actor=actor)
            elif kind == "ai_model":
                service.set_model(value, actor=actor)
            elif kind in {"ai_limit_user", "ai_limit_chat", "ai_limit_token"}:
                service.set_daily_limit(kind.rsplit("_", 1)[-1], value, actor=actor)
            else:
                service.set_system_prompt(value, actor=actor)
        except AiSettingsError as exc:
            await self.bot.send(chat_id, f"⚠️ {exc}")
            return
        note = {
            "ai_key": "✅ کلید API ذخیره شد (AES-GCM). پیام حاوی کلید از چت حذف شد.",
            "ai_url": "✅ آدرس پایه ذخیره شد.",
            "ai_model": "✅ نام مدل ذخیره شد.",
            "ai_prompt": "✅ راهنمای سیستم ذخیره شد.",
            "ai_limit_user": "✅ سقف روزانهٔ هر کاربر ذخیره شد.",
            "ai_limit_chat": "✅ سقف روزانهٔ هر چت ذخیره شد.",
            "ai_limit_token": "✅ سقف توکن روزانهٔ هر کاربر ذخیره شد.",
        }[kind]
        await self._ai_view(chat_id, None, note=note)

    async def _ai_test(self, chat_id: Any, message_id: Any) -> None:
        settings = self.app.ai_assistant.public()
        if not settings["api_key_present"]:
            await self._ai_view(
                chat_id, message_id, note="⚠️ کلید API ثبت نشده است."
            )
            return
        await self._show(
            chat_id, message_id,
            "🧪 در حال ارسال یک پیام تست کوتاه به API…",
            self._kb([[{"text": "⏳ در حال تست", "callback_data": "adm:ai"}]]),
        )
        reply = await self.app.ai.test_connection()
        # The owner's own test calls are API spend too: count them in the
        # metrics/tokens view, never against a customer's cap.
        quota = getattr(self.app, "ai_quota", None)
        if quota is not None:
            quota.record(
                "owner", "owner",
                prompt_tokens=int(getattr(reply, "prompt_tokens", 0) or 0),
                completion_tokens=int(getattr(reply, "completion_tokens", 0) or 0),
                ok=bool(reply.ok),
            )
        if reply.ok:
            note = (
                "✅ اتصال سالم\n"
                f"پینگ: {reply.latency_ms} میلی‌ثانیه\n"
                f"مدل: {reply.model}\n"
                f"پاسخ: {reply.text[:180]}"
            )
        else:
            note = (
                f"⚠️ تست ناموفق: {reply.error_code}\n"
                f"{reply.error_text[:200]}\n"
                f"پینگ: {reply.latency_ms} میلی‌ثانیه"
            )
            if reply.error_code == "PROXY_UNAVAILABLE":
                note += "\n\n⛔ تونل محلی در دسترس نیست و اتصال مستقیم عمداً انجام نشد؛ اول تونل را وصل کن."
        await self._ai_view(chat_id, message_id, note=note)

    # ------------------------------------------------------------------ admin

    async def _login_view(self, chat_id: Any, message_id: Any) -> None:
        # A pair added after startup (panel, dashboard or CLI) must serve the
        # next login without restarting the engine.
        try:
            self.app.apply_stored_api_pair()
        except Exception:  # the view must render regardless
            log.warning("could not refresh the app API pair", exc_info=True)
        sessions = self.app.sessions.list_sessions()
        lines = [
            "🔑 ورود مستقیم به اکانت تلگرام",
            (
                "فقط شمارهٔ موبایل و کد تأیید لازم است؛ api_id/api_hash از اعتبارنامهٔ "
                "فعال سیستم به‌صورت خودکار استفاده می‌شود."
            ),
            "",
        ]
        if sessions:
            lines.append("اکانت‌های ثبت‌شده:")
            for row in sessions[:8]:
                lines.append(f"• {row.get('label') or 'اکانت'} — {row.get('status')}")
        else:
            lines.append("هنوز اکانتی ثبت نشده است.")
        rows = [
            [{"text": "➕ افزودن و ورود اکانت جدید", "callback_data": "adm:login:new"}],
            [{"text": "🔙 بازگشت", "callback_data": "adm:home"}],
        ]
        await self._show(chat_id, message_id, "\n".join(lines), self._kb(rows))

    def _login_keypad(self, user_id: Any) -> dict[str, Any]:
        flow = self._auth_flows.get(str(user_id), {})
        code = str(flow.get("code") or "")
        shown = " ".join(code) + (" _" * (5 - len(code)) if len(code) < 5 else "")
        rows = [
            [{"text": str(n), "callback_data": f"adm:login:d:{n}"} for n in (1, 2, 3)],
            [{"text": str(n), "callback_data": f"adm:login:d:{n}"} for n in (4, 5, 6)],
            [{"text": str(n), "callback_data": f"adm:login:d:{n}"} for n in (7, 8, 9)],
            [
                {"text": "⌫ پاک کردن", "callback_data": "adm:login:back"},
                {"text": "0", "callback_data": "adm:login:d:0"},
                {"text": "✅ تأیید کد", "callback_data": "adm:login:ok"},
            ],
            [{"text": "✖️ انصراف", "callback_data": "adm:login:cancel"}],
        ]
        return self._kb(rows) | {
            "_text": (
                "🔐 کد تأیید را با کیپد شیشه‌ای وارد کنید.\n"
                "کد را در چت تایپ نکنید؛ تلگرام کد ارسال‌شده در متن را باطل می‌کند.\n\n"
                f"کد: <code>{html.escape(shown)}</code>\n"
                f"شماره: {mask_phone(str(flow.get('phone') or ''))}"
            )
        }

    async def _show_login_keypad(
        self, chat_id: Any, user_id: Any, message_id: Any = None
    ) -> None:
        keyboard = self._login_keypad(user_id)
        text = str(keyboard.pop("_text"))
        await self._show(chat_id, message_id, text, keyboard, parse_mode="HTML")

    async def _start_login_phone(
        self, chat_id: Any, user_id: Any, raw_phone: str
    ) -> None:
        phone = "".join(ch for ch in str(raw_phone or "") if ch.isdigit() or ch == "+")
        if len(phone.lstrip("+")) < 8:
            await self.bot.send(chat_id, "⛔️ شمارهٔ موبایل معتبر نیست. با +98 شروع کنید.")
            return
        try:
            account = await asyncio.to_thread(
                self.app.sessions.register,
                f"اکانت {mask_phone(phone)}",
                phone=phone,
                actor=f"manager:{user_id}",
            )
            started = await self.app.sessions.start_login(int(account["id"]), phone)
        except Exception as exc:  # noqa: BLE001 - shown to the owner
            await self.bot.send(
                chat_id,
                "⛔️ ارسال کد انجام نشد: " + str(exc)[:300]
                + "\nاگر اعتبارنامهٔ API فعال ندارید، در تنظیمات API یک‌بار ثبتش کنید.",
            )
            return
        self._auth_flows[str(user_id)] = {
            "account_id": int(account["id"]),
            "phone": phone,
            "code": "",
            "step": "code",
            "phone_masked": started.get("phone_masked") or mask_phone(phone),
        }
        await self._show_login_keypad(chat_id, user_id)

    async def _login_digit(
        self, chat_id: Any, user_id: Any, message_id: Any, digit: str
    ) -> None:
        flow = self._auth_flows.get(str(user_id))
        if flow is None:
            await self._login_view(chat_id, message_id)
            return
        code = str(flow.get("code") or "")
        if digit.isdigit() and len(code) < 5:
            flow["code"] = code + digit
        await self._show_login_keypad(chat_id, user_id, message_id)

    async def _submit_login_code(
        self, chat_id: Any, user_id: Any, message_id: Any = None
    ) -> None:
        flow = self._auth_flows.get(str(user_id))
        if flow is None:
            await self._login_view(chat_id, message_id)
            return
        code = str(flow.get("code") or "")
        if len(code) != 5:
            await self.bot.send(chat_id, "⚠️ کد باید ۵ رقم باشد.")
            return
        try:
            result = await self.app.sessions.submit_code(int(flow["account_id"]), code)
        except Exception as exc:  # noqa: BLE001 - shown to the owner
            keyboard = self._login_keypad(user_id)
            keyboard.pop("_text", None)
            await self.bot.send(
                chat_id, "⛔️ کد تأیید نشد: " + str(exc)[:300],
                reply_markup=keyboard,
            )
            return
        if result.get("status") == "password_needed":
            flow["step"] = "password"
            flow["code"] = ""
            self._remember(user_id, kind="telegram_login_password")
            await self.bot.send(
                chat_id,
                "🔐 این اکانت رمز دو مرحله‌ای دارد. رمز را در یک پیام بفرستید؛ "
                "پیام بلافاصله پس از استفاده حذف می‌شود.",
            )
            return
        await self._login_finished(chat_id, user_id, result)

    async def _submit_login_password(
        self, chat_id: Any, user_id: Any, password: str
    ) -> None:
        flow = self._auth_flows.get(str(user_id))
        if flow is None:
            await self.bot.send(chat_id, "درخواست ورود منقضی شده است؛ دوباره شروع کنید.")
            return
        try:
            result = await self.app.sessions.submit_password(
                int(flow["account_id"]), password
            )
        except Exception as exc:  # noqa: BLE001 - shown to the owner
            self._remember(user_id, kind="telegram_login_password")
            await self.bot.send(chat_id, "⛔️ رمز پذیرفته نشد: " + str(exc)[:300])
            return
        await self._login_finished(chat_id, user_id, result)

    async def _login_finished(
        self, chat_id: Any, user_id: Any, result: dict[str, Any]
    ) -> None:
        self._auth_flows.pop(str(user_id), None)
        self.clear(user_id)
        name = person_label(
            result.get("name"), username=result.get("username"),
            phone=result.get("phone_masked"),
        )
        await self.bot.send(
            chat_id,
            f"✅ ورود انجام شد.\nحساب: {name}\n"
            "این اکانت اکنون در فهرست سشن‌های فعال است.",
            reply_markup=self._kb([[{"text": "🔑 سشن‌ها", "callback_data": "adm:login"}]]),
        )

    async def _cancel_login(self, chat_id: Any, user_id: Any, message_id: Any) -> None:
        flow = self._auth_flows.pop(str(user_id), None)
        self.clear(user_id)
        if flow is not None:
            try:
                await self.app.sessions.cancel_login(int(flow["account_id"]))
            except Exception:  # local cancel is best effort
                log.warning("could not cancel login", exc_info=True)
        await self._login_view(chat_id, message_id)

    async def handle_auth_text(
        self, chat_id: Any, user_id: Any, text: str, message_id: Any = None
    ) -> bool:
        """Accept a code typed with spaces/dashes as a fallback to the keypad."""
        flow = self._auth_flows.get(str(user_id))
        if flow is None or flow.get("step") != "code":
            return False
        value = str(text or "").strip()
        if not re.fullmatch(r"[\d\s\-]+", value):
            return False
        digits = "".join(ch for ch in value if ch.isdigit())
        if len(digits) != 5:
            return False
        if message_id:
            await self.bot.delete_message(chat_id, int(message_id))
        flow["code"] = digits
        await self._submit_login_code(chat_id, user_id)
        return True

    async def admin_home(self, chat_id: Any, *, message_id: Any = None) -> None:
        stop = self.app.state.is_global_stop()
        text = (
            "🪟 کنترل‌پنل مدیریت کل\n"
            f"حالت: {'Mock (تمرینی)' if self.app.config.mock_mode else 'واقعی'}\n"
            f"Kill-Switch: {'⏸ متوقف' if stop else '▶️ فعال'}\n\n"
            "هر بخش را انتخاب کنید؛ همهٔ صفحات در همین پیام باز می‌شوند."
        )
        rows = [
            [{"text": "👥 مدیریت مشترکین", "callback_data": "adm:customers"}],
            [{"text": "✅ صف تایید", "callback_data": "adm:review"}],
            [{
                "text": f"⏳ صف بررسی و تایید ({self._pending_payments()})",
                "callback_data": "adm:payq",
            }],
            [{"text": "💳 تنظیمات پرداخت", "callback_data": "adm:paycfg"}],
            [{"text": "📦 تعرفه‌ها", "callback_data": "adm:plans"}],
            [{"text": "🧾 اشتراک‌ها", "callback_data": "adm:subs"}],
            [{"text": "📈 مانیتورینگ", "callback_data": "adm:monitor"}],
            [{"text": "🌐 تونل", "callback_data": "adm:tunnel"}],
            [{"text": "🤖 ربات‌ساز", "callback_data": "adm:subbots"}],
            [{"text": "🔑 ورود اکانت تلگرام", "callback_data": "adm:login"}],
            [{"text": "🌐 مرکز برند و سفارش‌ها", "callback_data": "hub:adm"}],
            [{"text": "📢 کانال اجباری", "callback_data": "adm:channel"}],
            [{"text": "🤖 تنظیمات هوش مصنوعی", "callback_data": "adm:ai"}],
            [{"text": "⬆️ بروزرسانی", "callback_data": "adm:update"}],
            [{"text": "🛑 Kill-Switch", "callback_data": "adm:kill"}],
        ]
        await self._show(chat_id, message_id, text, self._kb(rows))

    def _pending_payments(self) -> int:
        try:
            return int(self.app.payments.pending_count())
        except Exception:  # noqa: BLE001 - a count never blocks the menu
            log.debug("_pending_payments: ignored error", exc_info=True)
            return 0

    async def _admin_route(
        self, chat_id: Any, user_id: Any, message_id: Any, action: str
    ) -> None:
        if action == "login":
            await self._login_view(chat_id, message_id)
        elif action == "login:new":
            self._remember(user_id, kind="telegram_login_phone")
            await self._show(
                chat_id, message_id,
                "📱 شمارهٔ موبایل اکانت تلگرام را با فرمت +98… بفرستید.\n"
                "نیازی به api_id/api_hash نیست؛ اعتبارنامهٔ فعال سیستم خودکار استفاده می‌شود.",
                self._kb([[{"text": "🔙 انصراف", "callback_data": "adm:login"}]]),
            )
        elif action == "login:back":
            flow = self._auth_flows.get(str(user_id))
            if flow is not None:
                flow["code"] = str(flow.get("code") or "")[:-1]
            await self._show_login_keypad(chat_id, user_id, message_id)
        elif action == "login:ok":
            await self._submit_login_code(chat_id, user_id, message_id)
        elif action == "login:cancel":
            await self._cancel_login(chat_id, user_id, message_id)
        elif action.startswith("login:d:"):
            await self._login_digit(chat_id, user_id, message_id, action.rsplit(":", 1)[1])
        elif action in {"", "home"}:
            await self.admin_home(chat_id, message_id=message_id)
        elif action == "payq":
            await self._payment_queue_view(chat_id, message_id)
        elif action.startswith("pay:ok:"):
            await self._payment_decide(
                chat_id, user_id, message_id, action.split(":", 2)[2], approve=True
            )
        elif action.startswith("pay:no:"):
            await self._payment_decide(
                chat_id, user_id, message_id, action.split(":", 2)[2], approve=False
            )
        elif action == "paycfg":
            await self._payment_settings_view(chat_id, message_id)
        elif action == "paycfg:edit":
            await self._ask_payment_settings(chat_id, user_id, message_id)
        elif action == "customers":
            await self._customers_view(chat_id, message_id, subs=False)
        elif action == "subs":
            await self._customers_view(chat_id, message_id, subs=True)
        elif action.startswith("cust:"):
            await self._customer_admin_route(
                chat_id, user_id, message_id, action.split(":", 1)[1]
            )
        elif action == "review":
            await self._review_view(chat_id, message_id)
        elif action.startswith("rev:"):
            await self._review_decide(chat_id, message_id, action[4:])
        elif action == "plans":
            await self._plans_view(chat_id, user_id, message_id, admin=True)
        elif action.startswith("plan:edit:"):
            await self._ask_plan_edit(chat_id, user_id, message_id, action.split(":", 2)[2])
        elif action.startswith("plan:price:"):
            await self._ask_plan_field(
                chat_id, user_id, message_id, "price", action.split(":", 2)[2]
            )
        elif action.startswith("plan:days:"):
            await self._ask_plan_field(
                chat_id, user_id, message_id, "days", action.split(":", 2)[2]
            )
        elif action.startswith("plan:quota:"):
            await self._ask_plan_field(
                chat_id, user_id, message_id, "quota", action.split(":", 2)[2]
            )
        elif action.startswith("plan:off:"):
            await self._set_plan_active(chat_id, message_id, action.split(":", 2)[2], False)
        elif action.startswith("plan:on:"):
            await self._set_plan_active(chat_id, message_id, action.split(":", 2)[2], True)
        elif action.startswith("plan:"):
            await self._plan_detail(chat_id, user_id, message_id, action.split(":", 1)[1], admin=True)
        elif action == "ai":
            await self._ai_view(chat_id, message_id)
        elif action == "ai:toggle":
            await self._ai_toggle(chat_id, message_id)
        elif action == "ai:key":
            await self._ask_ai_field(
                chat_id, user_id, message_id, "ai_key", "✏️ کلید API جدید",
                "مثال: sk-… (فقط رمزنگاری‌شده ذخیره می‌شود و پیام شما بلافاصله حذف می‌شود)",
            )
        elif action == "ai:url":
            await self._ask_ai_field(
                chat_id, user_id, message_id, "ai_url", "🌐 آدرس پایهٔ API",
                "مثال: https://api.openai.com/v1 یا آدرس سرور سازگار",
            )
        elif action == "ai:model":
            await self._ask_ai_field(
                chat_id, user_id, message_id, "ai_model", "🧠 نام مدل",
                "مثال: gpt-4o-mini یا نام مدل روی سرور خودت",
            )
        elif action == "ai:prompt":
            await self._ask_ai_field(
                chat_id, user_id, message_id, "ai_prompt",
                "📝 راهنمای سیستم (System Prompt)",
                "نقش دستیار، تعرفه‌ها و راهنمای ارجاع به @Alinazirii را در یک پیام بفرست.",
            )
        elif action.startswith("ai:limit:"):
            kind = action.split(":", 2)[2]
            spec = {
                "user": ("👤 سقف درخواست روزانهٔ هر کاربر", "ai_limit_user"),
                "chat": ("👥 سقف درخواست روزانهٔ هر چت", "ai_limit_chat"),
                "token": ("🔤 سقف توکن روزانهٔ هر کاربر", "ai_limit_token"),
            }.get(kind)
            if spec is not None:
                await self._ask_ai_field(
                    chat_id, user_id, message_id, spec[1], spec[0],
                    "یک عدد کامل بفرست (۰ = بی‌سقف). این سقف هر شب از نو محاسبه می‌شود.",
                )
        elif action == "ai:test":
            await self._ai_test(chat_id, message_id)
        elif action == "monitor":
            await self._monitor_view(chat_id, message_id)
        elif action == "tunnel":
            await self._tunnel_view(chat_id, message_id)
        elif action == "tun:add":
            await self._tunnel_add_prompt(chat_id, user_id, message_id)
        elif action.startswith("tun:"):
            await self._tunnel_action(chat_id, message_id, action[4:])
        elif action == "core:install":
            await self._core_install(chat_id, message_id)
        elif action == "subbots":
            await self._subbots_view(chat_id, message_id)
        elif action.startswith("sb:ai:"):
            await self._toggle_sub_bot_ai(chat_id, message_id, action[6:])
        elif action == "sb:add":
            self._remember(user_id, kind="subbot_token")
            await self._show(
                chat_id, message_id,
                "🤖 ربات جدید\nتوکن BotFather را در یک پیام بفرستید؛ پیام پس از ثبت حذف می‌شود.",
                self._kb([[{"text": "🔙 انصراف", "callback_data": "adm:subbots"}]]),
            )
        elif action == "channel":
            await self._channel_view(chat_id, message_id)
        elif action == "ch:verify":
            await self._channel_verify(chat_id, message_id)
        elif action == "ch:change":
            self._remember(user_id, kind="channel_ref")
            await self._show(
                chat_id, message_id,
                "✏️ کانال اجباری جدید را بفرستید: @username یا شناسهٔ عددی (-100…).\n"
                "ربات بررسی‌کننده باید در کانال جدید ادمین باشد؛ همین حالا با "
                "getChatMember بررسی می‌شود.",
                self._kb([[{"text": "🔙 انصراف", "callback_data": "adm:channel"}]]),
            )
        elif action == "update":
            await self._update_view(chat_id, message_id)
        elif action == "kill":
            await self._kill_view(chat_id, message_id)
        elif action in {"kill:on", "kill:off"}:
            self.app.set_global_stop(action.endswith("on"))
            await self._kill_view(chat_id, message_id)
        else:
            await self.admin_home(chat_id, message_id=message_id)

    async def _customers_view(
        self, chat_id: Any, message_id: Any, *, subs: bool
    ) -> None:
        customers = self.app.customers.list_customers()[:MAX_ROWS]
        title = "🧾 اشتراک‌ها" if subs else "👥 مدیریت مشترکین"
        if not customers:
            text = title + "\nهنوز مشتری‌ای ثبت نشده است."
        else:
            lines = [title, ""]
            rows = []
            for row in customers:
                plan = row.get("plan_name") or row.get("plan_code") or "بدون پلن"
                status_fa = row.get("status_fa") or row.get("status") or "فعال"
                if subs:
                    exp = row.get("subscription_expires_at") or "—"
                    lines.append(
                        f"• {row.get('name') or row.get('code')} | {plan} | {exp}"
                    )
                else:
                    lines.append(
                        f"• {row.get('name') or row.get('code')} | {plan} | {status_fa}"
                    )
                rows.append([{
                    "text": f"{row.get('name') or row.get('code')} | {plan}",
                    "callback_data": f"adm:cust:{row['id']}",
                }])
            rows.append([{"text": "🔙 بازگشت", "callback_data": "adm:home"}])
            await self._show(chat_id, message_id, _clip("\n".join(lines)), self._kb(rows))
            return
        await self._show(
            chat_id, message_id, _clip(text),
            self._kb([[{"text": "🔙 بازگشت", "callback_data": "adm:home"}]]),
        )

    async def _customer_detail(self, chat_id: Any, message_id: Any, raw_id: str) -> None:
        try:
            customer_id = int(raw_id)
        except (TypeError, ValueError):
            customer_id = 0
        overview = self.app.customers.overview(customer_id)
        if overview is None:
            await self._show(
                chat_id, message_id, "⛔️ مشتری پیدا نشد.",
                self._kb([[{"text": "🔙 بازگشت", "callback_data": "adm:customers"}]]),
            )
            return
        handle = str(overview.get("telegram_username") or "").strip()
        handle_line = f"نام کاربری: @{handle}\n" if handle else ""
        text = (
            f"👤 {overview.get('name') or overview.get('code')}\n"
            f"یادداشت/کد داخلی: {overview.get('code')}\n"
            f"{handle_line}"
            f"شماره: {overview.get('phone_number') or '—'}\n"
            f"وضعیت: {overview.get('account_status')}\n"
            f"پلن: {overview.get('plan_code') or '—'}\n"
            f"گروه‌ها: {overview.get('selected_groups')} از "
            f"{overview.get('max_destinations') or 'بی‌سقف'}\n"
            f"سهمیهٔ روزانه: {overview.get('daily_quota')} | امروز: {overview.get('daily_sent_count')}\n"
            f"کل ارسال: {overview.get('total_sent_count')}\n"
            f"اعتبار: {_tomans(overview.get('credit_balance') or 0)}\n"
            f"پایان اشتراک: {overview.get('expiration_date') or '—'}\n"
            f"کانال مبدأ: {overview.get('source_channel_ref') or '—'}"
        )
        rows = [
            [{"text": "➕ تمدید اشتراک", "callback_data": f"adm:cust:ext:{customer_id}"}],
            [{"text": "✏️ تغییر نام نمایشی", "callback_data": f"adm:cust:name:{customer_id}"}],
            [{
                "text": "✅ فعال‌سازی" if overview.get("subscription_status") != "active"
                else "🛑 لغو و تعلیق فوری",
                "callback_data": (
                    f"adm:cust:act:{customer_id}"
                    if overview.get("subscription_status") != "active"
                    else f"adm:cust:susp:{customer_id}"
                ),
            }],
            [{"text": "🔙 بازگشت به مشترکین", "callback_data": "adm:customers"}],
        ]
        await self._show(chat_id, message_id, text, self._kb(rows))

    async def _customer_admin_route(
        self, chat_id: Any, user_id: Any, message_id: Any, action: str
    ) -> None:
        parts = action.split(":")
        if parts[0] == "ext" and len(parts) == 2:
            await self._customer_extend_view(chat_id, user_id, message_id, parts[1])
        elif parts[0] == "ext" and len(parts) == 3 and parts[2] == "custom":
            try:
                customer_id = int(parts[1])
            except (TypeError, ValueError):
                return
            self._remember(
                user_id, kind="customer_days", customer_id=customer_id
            )
            await self._show(
                chat_id, message_id,
                "➕ تعداد روز دلخواه را به عدد بفرستید (۱ تا ۳۶۵۰).",
                self._kb([[{
                    "text": "🔙 بازگشت",
                    "callback_data": f"adm:cust:ext:{customer_id}",
                }]]),
            )
        elif parts[0] == "ext" and len(parts) == 3:
            await self._customer_extend(chat_id, message_id, parts[1], parts[2])
        elif parts[0] == "susp" and len(parts) == 2:
            await self._customer_suspend_view(chat_id, message_id, parts[1])
        elif parts[0] == "susp" and len(parts) == 3:
            await self._customer_suspend(chat_id, message_id, parts[1])
        elif parts[0] == "act":
            await self._customer_activate(chat_id, message_id, parts[-1])
        elif parts[0] == "name" and len(parts) == 2:
            customer_id = parts[1]
            self._remember(user_id, kind="customer_name", customer_id=customer_id)
            await self._show(
                chat_id, message_id,
                "✏️ نام نمایشی دلخواه این مشتری را بفرستید. این نام در همهٔ پنل‌ها "
                "و گزارش‌ها جای آیدی عددی نمایش داده می‌شود.",
                self._kb([[{"text": "🔙 انصراف", "callback_data": f"adm:cust:{customer_id}"}]]),
            )
        else:
            await self._customer_detail(chat_id, message_id, parts[-1])

    async def _customer_extend_view(
        self, chat_id: Any, user_id: Any, message_id: Any, raw_id: str
    ) -> None:
        rows = [[
            {"text": "➕ ۷ روز", "callback_data": f"adm:cust:ext:{raw_id}:7"},
            {"text": "➕ ۳۰ روز", "callback_data": f"adm:cust:ext:{raw_id}:30"},
            {"text": "➕ ۹۰ روز", "callback_data": f"adm:cust:ext:{raw_id}:90"},
        ], [{"text": "✏️ تعداد دلخواه", "callback_data": f"adm:cust:ext:{raw_id}:custom"}],
           [{"text": "🔙 بازگشت به مشترک", "callback_data": f"adm:cust:{raw_id}"}]]
        await self._show(
            chat_id, message_id,
            "➕ تمدید اشتراک\nمدت تمدید را انتخاب کنید (از تاریخ پایان فعلی محاسبه می‌شود).",
            self._kb(rows),
        )

    async def _customer_extend(
        self, chat_id: Any, message_id: Any, raw_id: str, raw_days: str
    ) -> None:
        try:
            customer_id = int(raw_id)
            days = int(raw_days)
            await asyncio.to_thread(
                self.app.customers.extend_subscription, customer_id, days,
                actor="manager",
            )
        except Exception as exc:  # noqa: BLE001 - reported to the owner
            await self._show(
                chat_id, message_id, "⛔️ تمدید انجام نشد: " + str(exc)[:300],
                self._kb([[{"text": "🔙 بازگشت", "callback_data": f"adm:cust:{raw_id}"}]]),
            )
            return
        await self._customer_detail(chat_id, message_id, raw_id)

    async def _customer_suspend_view(
        self, chat_id: Any, message_id: Any, raw_id: str
    ) -> None:
        await self._show(
            chat_id, message_id,
            "🛑 لغو و تعلیق فوری\n"
            "با تأیید، وضعیت مشترک به suspended می‌رود و ارسال گروه‌های او "
            "متوقف می‌شود. داده‌ها حذف نمی‌شوند. مطمئن هستید؟",
            self._kb([
                [{
                    "text": "✅ بله، تعلیق کن",
                    "callback_data": f"adm:cust:susp:{raw_id}:yes",
                }],
                [{"text": "❌ انصراف", "callback_data": f"adm:cust:{raw_id}"}],
            ]),
        )

    async def _customer_suspend(
        self, chat_id: Any, message_id: Any, raw_id: str
    ) -> None:
        try:
            result = await asyncio.to_thread(
                self.app.customers.suspend, int(raw_id), actor="manager"
            )
        except Exception as exc:  # noqa: BLE001
            await self._show(
                chat_id, message_id, "⛔️ تعلیق انجام نشد: " + str(exc)[:300],
                self._kb([[{"text": "🔙 بازگشت", "callback_data": f"adm:cust:{raw_id}"}]]),
            )
            return
        await self._show(
            chat_id, message_id,
            "🛑 اشتراک تعلیق شد.\nگروه‌های غیرفعال‌شده: "
            f"{len(result.get('disabled_destinations') or [])}",
            self._kb([[{"text": "👤 مشخصات", "callback_data": f"adm:cust:{raw_id}"},
                       {"text": "👥 مشترکین", "callback_data": "adm:customers"}]]),
        )

    async def _customer_activate(
        self, chat_id: Any, message_id: Any, raw_id: str
    ) -> None:
        try:
            await asyncio.to_thread(self.app.customers.activate, int(raw_id), actor="manager")
        except Exception as exc:  # noqa: BLE001
            await self._show(
                chat_id, message_id, "⛔️ فعال‌سازی انجام نشد: " + str(exc)[:300],
                self._kb([[{"text": "🔙 بازگشت", "callback_data": f"adm:cust:{raw_id}"}]]),
            )
            return
        await self._customer_detail(chat_id, message_id, raw_id)

    async def _payment_queue_view(self, chat_id: Any, message_id: Any) -> None:
        rows = await asyncio.to_thread(self.app.payments.pending_receipts, MAX_ROWS)
        if not rows:
            await self._show(
                chat_id, message_id,
                "✅ صف بررسی رسیدها خالی است.",
                self._kb([
                    [{"text": "⚙️ تنظیمات پرداخت", "callback_data": "adm:paycfg"}],
                    [{"text": "🔙 بازگشت", "callback_data": "adm:home"}],
                ]),
            )
            return
        lines = ["⏳ صف بررسی و تایید رسیدها", ""]
        keyboard: list[list[dict[str, Any]]] = []
        for receipt in rows:
            username = receipt.get("telegram_username") or ""
            who = receipt.get("full_name") or "—"
            if username:
                who += f" (@{username})"
            lines.append(
                f"#{receipt['id']} | {who} | {receipt.get('telegram_user_id') or '—'} | "
                f"{receipt['plan_name']} | {_tomans(receipt['amount_toman'])}"
            )
            keyboard.append([
                {
                    "text": f"✅ تایید #{receipt['id']}",
                    "callback_data": f"adm:pay:ok:{receipt['id']}",
                },
                {
                    "text": f"❌ رد #{receipt['id']}",
                    "callback_data": f"adm:pay:no:{receipt['id']}",
                },
            ])
        keyboard.append([
            {"text": "⚙️ تنظیمات پرداخت", "callback_data": "adm:paycfg"},
            {"text": "🔙 بازگشت", "callback_data": "adm:home"},
        ])
        await self._show(chat_id, message_id, _clip("\n".join(lines)), self._kb(keyboard))

    async def _payment_decide(
        self, chat_id: Any, user_id: Any, message_id: Any, raw_id: str, *,
        approve: bool,
    ) -> None:
        try:
            receipt_id = int(raw_id)
        except (TypeError, ValueError):
            await self._show(
                chat_id, message_id, "⛔️ شناسهٔ رسید نامعتبر است.",
                self._kb([[{"text": "🔙 صف رسیدها", "callback_data": "adm:payq"}]]),
            )
            return
        try:
            result = await asyncio.to_thread(
                self.app.payments.decide,
                receipt_id, approve=approve, actor=f"manager:{user_id}",
            )
        except Exception as exc:  # noqa: BLE001 - reported to the owner
            from ..logging_setup import redact_text

            await self._show(
                chat_id, message_id,
                "⛔️ ثبت تصمیم انجام نشد: " + redact_text(str(exc), max_len=300),
                self._kb([[{"text": "🔙 صف رسیدها", "callback_data": "adm:payq"}]]),
            )
            return
        receipt = result.get("receipt") or {}
        if result.get("changed"):
            stamp = "✅ این رسید توسط مدیر تایید شد" if approve else "❌ این رسید توسط مدیر رد شد"
        else:
            stamp = (
                "ℹ️ این رسید قبلاً بررسی شده است: "
                + str(receipt.get("status_fa") or receipt.get("status") or "—")
            )
        if message_id:
            edited = await self.bot.edit_caption(chat_id, int(message_id), stamp)
            if not edited:
                await self.bot.send(chat_id, stamp)
        if result.get("changed"):
            await self._notify_receipt_customer(receipt, approve=approve)
        await self._payment_queue_view(chat_id, None)

    async def _notify_receipt_customer(
        self, receipt: dict[str, Any], *, approve: bool
    ) -> None:
        target = str(receipt.get("telegram_user_id") or "").strip()
        if not target.isdigit():
            return
        account_id = int(receipt.get("source_account_id") or 0)
        if account_id:
            # Bought inside a sub-bot: the decision must arrive there, because
            # that buyer may never have opened the manager bot.
            body, sub_keyboard = self._sub_bot_decision(receipt, approve=approve)
            delivered = await asyncio.to_thread(
                self.app.sub_bots.send_to, account_id, target, body, sub_keyboard
            )
            if delivered:
                return
        if approve:
            text = (
                "🎉 پرداخت شما تأیید شد و اشتراک شما فعال گردید!\n"
                "اکنون یکی از ربات‌های خود را در کانال مبدأ (کانالی که می‌خواهید "
                "از آن فوروارد شود) ادمین کنید و شناسه یا آیدی آن کانال را بفرستید."
            )
            keyboard = self._kb([
                [{"text": "📥 ثبت کانال مبدأ", "callback_data": "cust:source"}],
                [{"text": "🏠 پنل من", "callback_data": "cust:home"}],
            ])
        else:
            text = (
                "❌ رسید ارسالی شما مورد تایید قرار نگرفت. لطفاً با پشتیبانی در "
                "ارتباط باشید یا رسید معتبر ارسال کنید."
            )
            rows = []
            if receipt.get("plan_code"):
                rows.append([{
                    "text": "🔁 ارسال رسید جدید",
                    "callback_data": f"cust:plan:pay:{receipt['plan_code']}",
                }])
            rows.append([{"text": "💬 پشتیبانی", "callback_data": "cust:support"}])
            keyboard = self._kb(rows)
        await self.bot.send(target, text, reply_markup=keyboard)

    def _sub_bot_decision(
        self, receipt: dict[str, Any], *, approve: bool
    ) -> tuple[str, dict[str, Any]]:
        """The approval/rejection as the buyer's own bot words it."""
        if approve:
            body = (
                "🎉 پرداخت شما تایید شد و اشتراک فعال شد.\n"
                "وضعیت حساب، سهمیه و ربات‌ها را از «⚙️ وضعیت حساب و "
                "ربات‌های من» ببین."
            )
        else:
            body = (
                "❌ رسید ارسالی تایید نشد.\n"
                "می‌توانی از «💎 تعرفه‌ها» دوباره پلن بگیری و رسید تازه بفرستی، "
                "یا با پشتیبانی هماهنگ کنی."
            )
        keyboard = {"inline_keyboard": [
            [{"text": "💎 تعرفه‌ها و خرید", "callback_data": "sb:plans"}],
            [{"text": "💬 پشتیبانی", "url": SUPPORT_URL}],
        ]}
        return body, keyboard

    async def _apply_channel_ref(self, chat_id: Any, value: str) -> None:
        policy = self._channel_policy()
        verifier = int(policy.get("verifier_account_id") or 0)
        if not verifier:
            await self.bot.send(
                chat_id,
                "⛔️ ربات بررسی‌کننده تنظیم نشده است؛ ابتدا در همان صفحه آن را انتخاب کنید.",
                reply_markup=self._kb([[{"text": "📢 کانال", "callback_data": "adm:channel"}]]),
            )
            return
        check = await asyncio.to_thread(
            self.app.onboarding.verify_channel_access, verifier, value
        )
        if not check.get("ok"):
            await self.bot.send(
                chat_id,
                "⛔️ کانال تغییر نکرد: " + str(check.get("error") or "بررسی ناموفق")[:300],
                reply_markup=self._kb([[{"text": "📢 کانال", "callback_data": "adm:channel"}]]),
            )
            return
        try:
            await asyncio.to_thread(
                self.app.onboarding.set_policy,
                chat_ref=value, verifier_account_id=verifier, enabled=True,
                actor="manager",
            )
        except Exception as exc:  # noqa: BLE001
            await self.bot.send(chat_id, "⛔️ ذخیره نشد: " + str(exc)[:300])
            return
        await self.bot.send(
            chat_id, f"✅ کانال اجباری روی {value} تنظیم شد.",
            reply_markup=self._kb([[{"text": "📢 کانال و عضویت", "callback_data": "adm:channel"}]]),
        )

    async def _apply_source_channel(
        self, chat_id: Any, user_id: Any, value: str
    ) -> None:
        customer = self._customer_for(user_id)
        if customer is None:
            return
        try:
            result = await asyncio.to_thread(
                self.app.onboarding.check_source_channel,
                int(customer["id"]), value, actor=f"customer:{user_id}",
            )
        except Exception as exc:  # noqa: BLE001
            from ..logging_setup import redact_text

            await self.bot.send(
                chat_id,
                "⛔️ ثبت کانال انجام نشد: " + redact_text(str(exc), max_len=300),
                reply_markup=self._kb([[{"text": "🔙 پنل من", "callback_data": "cust:home"}]]),
            )
            return
        if not result.get("ok"):
            await self.bot.send(
                chat_id,
                "❌ " + str(result.get("error") or "تأیید کانال ناموفق بود"),
                reply_markup=self._kb([[{
                    "text": "🔁 تلاش دوباره", "callback_data": "cust:source",
                }]]),
            )
            return
        title = result.get("title") or result.get("external_id") or value
        await self.bot.send(
            chat_id,
            f"✅ کانال مبدأ ثبت و تأیید شد:\n{title}\n"
            "از این پس فوروارد از این کانال انجام می‌شود.",
            reply_markup=self._kb([
                [{"text": "🏠 پنل من", "callback_data": "cust:home"}],
            ]),
        )

    async def _payment_settings_view(self, chat_id: Any, message_id: Any) -> None:
        settings = await asyncio.to_thread(self.app.payments.settings)
        card = str(settings.get("card_number") or "")
        text = (
            "⚙️ تنظیمات پرداخت کارت‌به‌کارت\n"
            f"شماره کارت: <code>{html.escape(card) or '—'}</code>\n"
            f"صاحب حساب: {html.escape(str(settings.get('card_owner') or '—'))}\n"
            f"راهنمای کاربر: {html.escape(str(settings.get('instructions') or '—'))}\n\n"
            "همین مقادیر در دیتابیس (جدول settings) ذخیره می‌شوند و از CLI هم "
            "قابل تنظیم هستند."
        )
        await self._show(
            chat_id, message_id, text,
            self._kb([
                [{"text": "✏️ ویرایش اطلاعات کارت", "callback_data": "adm:paycfg:edit"}],
                [{"text": "⏳ صف رسیدها", "callback_data": "adm:payq"}],
                [{"text": "🔙 بازگشت", "callback_data": "adm:home"}],
            ]),
            parse_mode="HTML",
        )

    async def _ask_payment_settings(
        self, chat_id: Any, user_id: Any, message_id: Any
    ) -> None:
        settings = await asyncio.to_thread(self.app.payments.settings)
        self._remember(user_id, kind="payment_settings")
        await self._show(
            chat_id, message_id,
            "✏️ اطلاعات کارت را در یک پیام و با جداکنندهٔ | بفرستید:\n"
            "شماره کارت | نام صاحب حساب | متن راهنما (اختیاری)\n\n"
            f"مقدار فعلی: {settings.get('card_number') or '—'} | "
            f"{settings.get('card_owner') or '—'}",
            self._kb([[{"text": "🔙 انصراف", "callback_data": "adm:paycfg"}]]),
        )

    async def _apply_payment_settings(self, chat_id: Any, value: str) -> None:
        parts = [part.strip() for part in value.split("|")]
        if len(parts) < 2:
            await self.bot.send(
                chat_id,
                "⛔️ قالب درست نیست: شماره کارت | نام صاحب حساب | راهنما",
            )
            return
        try:
            settings = await asyncio.to_thread(
                self.app.payments.save_settings,
                card_number=parts[0],
                card_owner=parts[1],
                instructions=parts[2] if len(parts) > 2 else "",
                actor="manager",
            )
        except Exception as exc:  # noqa: BLE001 - validation is user-facing
            from ..logging_setup import redact_text

            await self.bot.send(
                chat_id, "⛔️ ذخیره نشد: " + redact_text(str(exc), max_len=300)
            )
            return
        await self.bot.send(
            chat_id,
            f"✅ تنظیمات پرداخت ذخیره شد.\nشماره کارت: {settings['card_number']}",
            reply_markup=self._kb([[{"text": "⚙️ تنظیمات", "callback_data": "adm:paycfg"}]]),
        )

    async def _review_view(self, chat_id: Any, message_id: Any) -> None:
        rows = self.app.review_rows(limit=MAX_ROWS)
        if not rows:
            await self._show(
                chat_id, message_id, "✅ صف تایید خالی است.",
                self._kb([[{"text": "🔙 بازگشت", "callback_data": "adm:home"}]]),
            )
            return
        lines = ["✅ صف تایید", ""]
        keyboard: list[list[dict[str, Any]]] = []
        for delivery_id, _status, title, error, excerpt in rows:
            lines.append(f"#{delivery_id} | {title} | {error}")
            if excerpt:
                lines.append(f"   «{excerpt}»")
            keyboard.append([
                {"text": f"✅ تایید #{delivery_id}", "callback_data": f"adm:rev:ok:{delivery_id}"},
                {"text": f"⛔️ رد #{delivery_id}", "callback_data": f"adm:rev:no:{delivery_id}"},
            ])
        keyboard.append([{"text": "🔙 بازگشت", "callback_data": "adm:home"}])
        await self._show(chat_id, message_id, _clip("\n".join(lines)), self._kb(keyboard))

    async def _review_decide(
        self, chat_id: Any, message_id: Any, action: str
    ) -> None:
        parts = action.split(":")
        approve = parts[0] == "ok"
        try:
            delivery_id = int(parts[1])
        except (IndexError, ValueError):
            delivery_id = 0
        self.app.approve_delivery(delivery_id, approve=approve)
        await self._review_view(chat_id, message_id)

    async def _ask_plan_edit(
        self, chat_id: Any, user_id: Any, message_id: Any, code: str
    ) -> None:
        plan = self.app.plans.get(code)
        if plan is None:
            await self._plans_view(chat_id, user_id, message_id, admin=True)
            return
        self._remember(user_id, kind="plan_edit", code=plan["code"])
        await self._show(
            chat_id, message_id,
            f"✏️ ویرایش پلن «{plan['name']}»\n"
            "چهار عدد را با کاما بفرستید:\n"
            "قیمت (تومان)، سقف گروه (۰=بی‌سقف)، سهمیهٔ روزانه، مدت اعتبار (روز)\n\n"
            f"مقدار فعلی: {plan.get('price_toman') or 0}، "
            f"{plan.get('group_limit') or 0}، {plan.get('daily_quota') or 0}، "
            f"{plan.get('duration_days') or 0}",
            self._kb([[{"text": "🔙 انصراف", "callback_data": f"adm:plan:{code}"}]]),
        )

    async def _ask_plan_field(
        self, chat_id: Any, user_id: Any, message_id: Any, field: str, code: str
    ) -> None:
        plan = self.app.plans.get(code)
        if plan is None:
            await self._plans_view(chat_id, user_id, message_id, admin=True)
            return
        labels = {
            "price": ("قیمت (تومان)", plan.get("price_toman") or 0, "plan_price"),
            "days": ("مدت اعتبار (روز)", plan.get("duration_days") or 0, "plan_days"),
            "quota": ("سهمیهٔ روزانه (پیام)", plan.get("daily_quota") or 0, "plan_quota"),
        }
        label, current, kind = labels[field]
        self._remember(user_id, kind=kind, code=plan["code"])
        await self._show(
            chat_id, message_id,
            f"✏️ {plan['name']} — {label}\n"
            "مقدار جدید را فقط به عدد بفرستید.\n\n"
            f"مقدار فعلی: {current}",
            self._kb([[{"text": "🔙 انصراف", "callback_data": f"adm:plan:{plan['code']}"}]]),
        )

    async def _apply_plan_field(
        self, chat_id: Any, kind: str, code: str, value: str
    ) -> None:
        field = {
            "plan_price": "price_toman",
            "plan_days": "duration_days",
            "plan_quota": "daily_quota",
        }.get(kind)
        if field is None:
            return
        try:
            amount = int(value.replace("٬", "").replace(",", "").strip())
        except (TypeError, ValueError):
            await self.bot.send(chat_id, "⛔️ فقط عدد بفرستید (بدون حرف یا واحد).")
            return
        if amount < 0:
            await self.bot.send(chat_id, "⛔️ مقدار نمی‌تواند منفی باشد.")
            return
        try:
            await asyncio.to_thread(
                self.app.plans.save, code, actor="manager", **{field: amount}
            )
        except Exception as exc:  # noqa: BLE001
            await self.bot.send(chat_id, "⛔️ ذخیره نشد: " + str(exc)[:300])
            return
        label = {
            "price_toman": "قیمت",
            "duration_days": "مدت اعتبار",
            "daily_quota": "سهمیهٔ روزانه",
        }[field]
        await self.bot.send(
            chat_id, f"✅ {label} پلن ذخیره شد: {amount:,}",
            reply_markup=self._kb([[{
                "text": "✏️ مشاهدهٔ پلن", "callback_data": f"adm:plan:{code}",
            }]]),
        )

    async def _apply_customer_days(
        self, chat_id: Any, customer_id: int, value: str
    ) -> None:
        try:
            days = int(value.strip())
            if not 1 <= days <= 3650:
                raise ValueError
            await asyncio.to_thread(
                self.app.customers.extend_subscription, customer_id, days,
                actor="manager",
            )
        except Exception as exc:  # noqa: BLE001
            await self.bot.send(chat_id, "⛔️ تمدید انجام نشد: " + str(exc)[:300])
            return
        await self.bot.send(
            chat_id, f"✅ اشتراک {days} روز تمدید شد.",
            reply_markup=self._kb([[{
                "text": "👤 مشخصات مشترک", "callback_data": f"adm:cust:{customer_id}",
            }]]),
        )

    async def _apply_plan_edit(
        self, chat_id: Any, user_id: Any, code: str, value: str
    ) -> None:
        parts = [part.strip() for part in value.replace("،", ",").split(",")]
        try:
            price, limit, quota, days = (int(part) for part in parts[:4])
        except (TypeError, ValueError):
            await self.bot.send(chat_id, "⛔️ قالب درست نیست: چهار عدد با کاما بفرستید.")
            return
        try:
            self.app.plans.save(
                code, price_toman=price, group_limit=limit,
                daily_quota=quota, duration_days=days, actor="manager",
            )
        except Exception as exc:  # noqa: BLE001 - validation is user-facing
            await self.bot.send(chat_id, "⛔️ ذخیره نشد: " + str(exc)[:300])
            return
        await self.bot.send(
            chat_id, "✅ پلن ذخیره شد.",
            reply_markup=self._kb([[{"text": "📦 مشاهدهٔ پلن", "callback_data": f"adm:plan:{code}"}]]),
        )

    async def _set_plan_active(
        self, chat_id: Any, message_id: Any, code: str, active: bool
    ) -> None:
        try:
            self.app.plans.save(code, active=active, actor="manager")
        except Exception as exc:  # noqa: BLE001 - reported inline
            await self._show(chat_id, message_id, "⛔️ " + str(exc)[:300],
                             self._kb([[{"text": "🔙", "callback_data": "adm:plans"}]]))
            return
        await self._plans_view(chat_id, None, message_id, admin=True)
        return

    async def _monitor_view(self, chat_id: Any, message_id: Any) -> None:
        status = await asyncio.to_thread(self.app.status_text)
        metrics = await asyncio.to_thread(self.app.metrics_text, 24)
        text = _clip("📈 مانیتورینگ\n\n" + status + "\n\n" + metrics)
        await self._show(
            chat_id, message_id, text,
            self._kb([
                [{"text": "🔄 بروزرسانی", "callback_data": "adm:monitor"}],
                [{"text": "🔙 بازگشت", "callback_data": "adm:home"}],
            ]),
        )

    TUNNEL_PAGE_SIZE = 5

    async def _tunnel_view(
        self, chat_id: Any, message_id: Any, page: int = 0
    ) -> None:
        status, profiles = await asyncio.to_thread(
            lambda: (
                self.app.tunnel.status(False),
                self.app.tunnel_profiles.list_profiles(),
            )
        )
        active = next((p for p in profiles if p.get("is_active")), None)
        pages = max(1, (len(profiles) + self.TUNNEL_PAGE_SIZE - 1) // self.TUNNEL_PAGE_SIZE)
        page = max(0, min(int(page), pages - 1))
        start = page * self.TUNNEL_PAGE_SIZE
        lines = [
            "🌐 شبکه، تونل و کانفیگ‌ها",
            f"هسته: {status.get('core_path') or 'یافت نشد'}",
            f"اجرا: {'✅' if status.get('running') else '⛔️'}",
            f"لیسنر: {'✅ آماده' if status.get('listener_ready') else '⛔️ بسته'}",
            f"پروفایل فعال: {(active or {}).get('name') or '—'}",
            f"آدرس محلی: {status.get('listener') or '—'}",
        ]
        if active and (active.get("last_status") or "") == "error":
            lines.append(
                "⚠️ پروفایل فعال خطا دارد؛ با «▶️ اتصال» روی یکی از کانفیگ‌های زیر امتحان کنید."
            )
        lines += [
            "",
            f"کانفیگ‌ها ({len(profiles)}) | صفحهٔ {page + 1} از {pages}",
            "برای اتصال، دکمهٔ «▶️ اتصال» همان کانفیگ را بزنید.",
        ]
        rows: list[list[dict[str, Any]]] = []
        if not profiles:
            lines.append("هنوز کانفیگی ثبت نشده است.")
        for profile in profiles[start:start + self.TUNNEL_PAGE_SIZE]:
            mark = "🟢" if profile.get("is_active") else "⚪️"
            detail = profile.get("last_error") or profile.get("last_status") or "—"
            lines.append(
                f"{mark} #{profile['id']} | {profile['name']} | "
                f"{profile['protocol']} | {_clip(str(detail), 40)}"
            )
            rows.append([
                {
                    "text": f"▶️ اتصال #{profile['id']}",
                    "callback_data": f"adm:tun:use:{profile['id']}",
                },
                {
                    "text": f"{mark} {profile['name']}"[:28],
                    "callback_data": f"adm:tun:p:{profile['id']}",
                },
            ])
        if pages > 1:
            nav: list[dict[str, Any]] = []
            if page > 0:
                nav.append({"text": "◀️ قبلی", "callback_data": f"adm:tun:pg:{page - 1}"})
            nav.append({"text": f"{page + 1}/{pages}", "callback_data": "adm:tunnel"})
            if page + 1 < pages:
                nav.append({"text": "بعدی ▶️", "callback_data": f"adm:tun:pg:{page + 1}"})
            rows.append(nav)
        rows.append([{"text": "➕ افزودن کانفیگ جدید", "callback_data": "adm:tun:add"}])
        rows.append([
            {"text": "🔌 اتصال به فعال", "callback_data": "adm:tun:connect"},
            {"text": "🔴 قطع تونل", "callback_data": "adm:tun:stop"},
        ])
        rows.append([{"text": "🧪 تست اتصال", "callback_data": "adm:tun:test"}])
        rows.append([{"text": "⬆️ نصب/به‌روزرسانی هسته", "callback_data": "adm:core:install"}])
        rows.append([
            {"text": "🔄 بروزرسانی", "callback_data": "adm:tunnel"},
            {"text": "🔙 بازگشت", "callback_data": "adm:home"},
        ])
        await self._show(chat_id, message_id, _clip("\n".join(lines)), self._kb(rows))

    def _tunnel_task(self, coro) -> None:
        """Run a slow tunnel action off the polling loop (keeps the bot snappy)."""
        task = asyncio.create_task(coro)
        jobs = getattr(self, "_tunnel_jobs", None)
        if jobs is None:
            jobs = self._tunnel_jobs = set()
        jobs.add(task)
        # A tunnel action that raises must not vanish: the callback keeps the
        # task referenced until it finishes and then records its error.
        task.add_done_callback(lambda finished: _forget_tunnel_job(jobs, finished))

    async def _run_tunnel_job(
        self, chat_id: Any, message_id: Any, work, label: str,
        profile_id: int | None = None,
    ) -> None:
        try:
            result = await asyncio.to_thread(work)
            note = (
                f"✅ {result}" if isinstance(result, str) and result
                else f"✅ {label}"
            )
        except Exception as exc:  # noqa: BLE001 - report, never kill polling
            note = f"⛔️ {label} انجام نشد: {str(exc)[:200]}"
        try:
            await self.bot.send(chat_id, note)
        except Exception:  # noqa: BLE001 - a dead wire must not fail the task
            log.exception("could not send the tunnel job result")
        try:
            if profile_id is not None:
                await self._tunnel_profile_view(chat_id, message_id, profile_id)
            else:
                await self._tunnel_view(chat_id, message_id)
        except Exception:  # noqa: BLE001 - the result was already reported
            log.exception("could not refresh the tunnel screen")

    async def _tunnel_profile_view(
        self, chat_id: Any, message_id: Any, profile_id: int
    ) -> None:
        profiles = await asyncio.to_thread(self.app.tunnel_profiles.list_profiles)
        profile = next((p for p in profiles if p.get("id") == int(profile_id)), None)
        if profile is None:
            await self._tunnel_view(chat_id, message_id)
            return
        text = (
            f"🧩 کانفیگ #{profile['id']}\n"
            f"نام: {profile['name']}\n"
            f"نوع: {profile['protocol']} | سرور: {profile.get('server_host')}:{profile.get('server_port')}\n"
            f"وضعیت: {profile.get('last_status') or '—'}\n"
            f"پینگ: {profile.get('last_ping_ms') or '—'} ms\n"
            f"فعال: {'✅' if profile.get('is_active') else '⛔️'}\n"
            f"آخرین خطا: {profile.get('last_error') or '—'}"
        )
        await self._show(
            chat_id, message_id, text,
            self._kb([
                [{"text": "⚡ اتصال و فعال‌سازی", "callback_data": f"adm:tun:use:{profile['id']}"}],
                [{"text": "🔍 تست پینگ و سلامت", "callback_data": f"adm:tun:ping:{profile['id']}"}],
                [{"text": "🗑 حذف کانفیگ", "callback_data": f"adm:tun:del:{profile['id']}"}],
                [{"text": "🔙 بازگشت به کانفیگ‌ها", "callback_data": "adm:tunnel"}],
            ]),
        )

    async def _tunnel_progress(self, chat_id: Any, message_id: Any, text: str) -> None:
        await self._show(
            chat_id, message_id, text,
            self._kb([[{"text": "🔙 مدیریت کانفیگ‌ها", "callback_data": "adm:tunnel"}]]),
        )

    async def _tunnel_action(self, chat_id: Any, message_id: Any, action: str) -> None:
        if action == "connect":
            await self._tunnel_progress(chat_id, message_id, "⏳ اتصال به کانفیگ فعال…")
            self._tunnel_task(self._run_tunnel_job(
                chat_id, message_id,
                lambda: self.app.tunnel_profiles.connect_active(actor="manager"),
                "اتصال به کانفیگ فعال",
            ))
            return
        if action == "stop":
            await asyncio.to_thread(self.app.tunnel_profiles.disconnect, actor="manager")
        elif action == "test":
            await self._tunnel_progress(chat_id, message_id, "⏳ تست اتصال…")
            self._tunnel_task(self._run_tunnel_job(
                chat_id, message_id,
                lambda: self.app.tunnel_profiles.test_active(actor="manager"),
                "تست اتصال",
            ))
            return
        elif action == "add":
            await self._tunnel_view(chat_id, message_id)
            return
        elif action.startswith("pg:"):
            await self._tunnel_view(chat_id, message_id, int(action[3:]))
            return
        elif action.startswith("p:"):
            await self._tunnel_profile_view(chat_id, message_id, int(action[2:]))
            return
        elif action.startswith("use:"):
            profile_id = int(action[4:])
            await self._tunnel_progress(
                chat_id, message_id, f"⏳ اتصال به کانفیگ #{profile_id}…"
            )

            def connect_chosen():
                self.app.tunnel_profiles.select_active(profile_id, actor="manager")
                return self.app.tunnel_profiles.connect_active(actor="manager")

            self._tunnel_task(self._run_tunnel_job(
                chat_id, message_id, connect_chosen,
                f"اتصال به کانفیگ #{profile_id}", profile_id=profile_id,
            ))
            return
        elif action.startswith("ping:"):
            profile_id = int(action[5:])
            await self._tunnel_progress(
                chat_id, message_id, f"⏳ تست پینگ کانفیگ #{profile_id}…"
            )
            def ping_chosen() -> str:
                payload = self.app.tunnel_profiles.tester(self.app.config)
                bot = (payload or {}).get("bot_api") or {}
                latency = bot.get("ms")
                return (
                    f"پینگ کانفیگ #{profile_id}: {latency} ms"
                    if latency else "تلگرام از این مسیر پاسخ نداد"
                )

            self._tunnel_task(self._run_tunnel_job(
                chat_id, message_id, ping_chosen,
                f"تست کانفیگ #{profile_id}", profile_id=profile_id,
            ))
            return
        elif action.startswith("del:"):
            profile_id = int(action[4:])
            try:
                await asyncio.to_thread(
                    self.app.tunnel_profiles.delete, profile_id, actor="manager"
                )
            except Exception as exc:  # noqa: BLE001
                await self.bot.send(chat_id, "⛔️ حذف انجام نشد: " + str(exc)[:300])
            await self._tunnel_view(chat_id, message_id)
            return
        await self._tunnel_view(chat_id, message_id)

    async def _apply_tunnel_config(self, chat_id: Any, value: str) -> None:
        try:
            result = await asyncio.to_thread(
                self.app.tunnel_profiles.import_many, value, actor="manager"
            )
        except Exception as exc:  # noqa: BLE001
            await self.bot.send(chat_id, "⛔️ کانفیگ ثبت نشد: " + str(exc)[:300])
            return
        imported = result.get("imported") or []
        errors = result.get("errors") or []
        lines = [f"✅ {len(imported)} کانفیگ ثبت شد."]
        if errors:
            lines.append(f"⚠️ {len(errors)} خط نامعتبر رد شد:")
            for item in errors[:3]:
                lines.append(f"- خط {item.get('line')}: {item.get('error')}")
        await self.bot.send(
            chat_id, "\n".join(lines),
            reply_markup=self._kb([[{"text": "🌐 مدیریت کانفیگ‌ها", "callback_data": "adm:tunnel"}]]),
        )

    async def _tunnel_add_prompt(self, chat_id: Any, user_id: Any, message_id: Any) -> None:
        self._remember(user_id, kind="tunnel_config")
        await self._show(
            chat_id, message_id,
            "➕ کانفیگ جدید\n"
            "رشتهٔ کانفیگ را در یک پیام بفرستید (vless://، vmess://، trojan:// یا ss://).\n"
            "پیام شما پس از ثبت حذف می‌شود و مقدار کانفیگ هرگز نمایش داده نمی‌شود.",
            self._kb([[{"text": "🔙 انصراف", "callback_data": "adm:tunnel"}]]),
        )

    async def _core_install(self, chat_id: Any, message_id: Any) -> None:
        try:
            result = await asyncio.to_thread(self.app.tunnel.install_core)
        except Exception as exc:  # noqa: BLE001 - download/probe failures are reported
            from ..logging_setup import redact_text

            await self._show(
                chat_id, message_id,
                "⛔️ نصب هسته انجام نشد: " + redact_text(str(exc), max_len=300),
                self._kb([[{"text": "🔙 بازگشت", "callback_data": "adm:tunnel"}]]),
            )
            return
        if not result.get("ok"):
            await self._show(
                chat_id, message_id,
                "⛔️ " + str(result.get("error") or "نصب هسته انجام نشد."),
                self._kb([[{"text": "🔙 بازگشت", "callback_data": "adm:tunnel"}]]),
            )
            return
        await self._show(
            chat_id, message_id,
            f"✅ هسته آماده است.\nنسخه: {result.get('version') or '—'}\n"
            f"مسیر: {result.get('path') or result.get('target') or '—'}",
            self._kb([[{"text": "🔙 بازگشت", "callback_data": "adm:tunnel"}]]),
        )

    async def _subbots_view(self, chat_id: Any, message_id: Any) -> None:
        bots = self.app.sub_bots.list_bots()
        flow = getattr(self.app, "ai_support", None)
        try:
            global_ai = bool(flow.enabled()) if flow is not None else False
        except Exception:  # noqa: BLE001 - an unreadable row must not break the view
            log.debug("_subbots_view: ignored error", exc_info=True)
            global_ai = False
        lines = [
            "🤖 ربات‌ساز",
            f"دستیار سراسری: {'روشن ✅' if global_ai else 'خاموش ⛔'}",
            "",
        ]
        for row in bots[:MAX_ROWS]:
            mark = "🟢" if row.get("running") else "🔴"
            lines.append(
                f"{mark} @{row.get('username') or '—'} | "
                f"{'فعال' if row.get('enabled') else 'غیرفعال'} | "
                f"{row.get('menu_count')} منو | "
                + (
                    "🤖 پاسخ هوشمند روشن"
                    if row.get("ai_enabled")
                    else "📋 منوی معمولی"
                )
            )
        if not bots:
            lines.append("هنوز رباتی ساخته نشده است.")
        rows = [[{"text": "➕ ساخت ربات جدید", "callback_data": "adm:sb:add"}]]
        for row in bots[:MAX_ROWS]:
            state = "روشن ✅" if row.get("ai_enabled") else "خاموش ⛔"
            name = row.get("username") or row.get("account_id")
            rows.append(
                [
                    {
                        "text": f"🤖 پاسخ هوشمند @{name}: {state}",
                        "callback_data": f"adm:sb:ai:{row.get('account_id')}",
                    }
                ]
            )
        rows.append([{"text": "🔙 بازگشت", "callback_data": "adm:home"}])
        await self._show(chat_id, message_id, "\n".join(lines), self._kb(rows))

    async def _toggle_sub_bot_ai(
        self, chat_id: Any, message_id: Any, raw_id: str
    ) -> None:
        """Flip one sub-bot's assistant switch; other bots keep the menu."""
        try:
            account_id = int(raw_id)
        except (TypeError, ValueError):
            await self._subbots_view(chat_id, message_id)
            return
        back = self._kb([[{"text": "🔙 ربات‌ها", "callback_data": "adm:subbots"}]])
        bots = await asyncio.to_thread(self.app.sub_bots.list_bots)
        row = next(
            (item for item in bots if int(item.get("account_id", 0)) == account_id),
            None,
        )
        if row is None:
            await self._show(chat_id, message_id, "⛔️ ربات پیدا نشد.", back)
            return
        try:
            await asyncio.to_thread(
                self.app.sub_bots.set_ai_enabled,
                account_id, not bool(row.get("ai_enabled")),
            )
        except Exception as exc:  # noqa: BLE001 - surfaced to the manager
            await self._show(
                chat_id, message_id,
                "⛔️ وضعیت پاسخ هوشمند تغییر نکرد: " + str(exc)[:200],
                back,
            )
            return
        await self._subbots_view(chat_id, message_id)

    async def _create_sub_bot(self, chat_id: Any, user_id: Any, token: str) -> None:
        try:
            result = await asyncio.to_thread(self.app.sub_bots.create, "ربات جدید", token)
        except Exception as exc:  # noqa: BLE001 - invalid token is user-facing
            await self.bot.send(chat_id, "⛔️ ساخت ربات انجام نشد: " + str(exc)[:300])
            return
        await self.bot.send(
            chat_id,
            f"✅ ربات @{result.get('username') or '—'} ساخته شد.",
            reply_markup=self._kb([[{"text": "🤖 ربات‌ها", "callback_data": "adm:subbots"}]]),
        )

    def _channel_policy(self) -> dict[str, Any]:
        try:
            return self.app.onboarding.policy()
        except Exception:  # noqa: BLE001 - policy is optional
            log.debug("_channel_policy: ignored error", exc_info=True)
            return {}

    def _channel_url(self, policy: dict[str, Any]) -> str:
        ref = str(policy.get("chat_ref") or "").strip()
        if not ref:
            return ""
        if ref.startswith(("https://t.me/", "http://t.me/")):
            return ref
        if ref.startswith("@"):
            return "https://t.me/" + ref[1:]
        if ref.startswith("t.me/"):
            return "https://" + ref
        return ""

    async def _channel_view(self, chat_id: Any, message_id: Any) -> None:
        policy = self._channel_policy()
        text = (
            "📢 کانال اجباری\n"
            f"وضعیت: {'فعال ✅' if policy.get('enabled') else 'غیرفعال'}\n"
            f"کانال: {policy.get('chat_ref') or '—'}\n"
            f"ربات بررسی‌کننده: {policy.get('verifier_account_id') or '—'}\n\n"
            "با «بررسی همه» وضعیت عضویت همهٔ مشترکین با getChatMember تازه می‌شود."
        )
        await self._show(
            chat_id, message_id, text,
            self._kb([
                [{"text": "🔍 بررسی همه", "callback_data": "adm:ch:verify"}],
                [{"text": "✏️ تغییر کانال رسمی", "callback_data": "adm:ch:change"}],
                [{"text": "🔙 بازگشت", "callback_data": "adm:home"}],
            ]),
        )

    async def _channel_verify(self, chat_id: Any, message_id: Any) -> None:
        result = await asyncio.to_thread(self.app.onboarding.verify_all, actor="manager")
        await self._show(
            chat_id, message_id,
            f"✅ بررسی انجام شد.\nبررسی‌شده: {result.get('checked', 0)} | "
            f"تغییر یافته: {result.get('changed', 0)} | "
            f"خطا: {len(result.get('failures') or [])}",
            self._kb([[{"text": "🔙 بازگشت", "callback_data": "adm:channel"}]]),
        )

    async def _update_view(self, chat_id: Any, message_id: Any) -> None:
        status = await asyncio.to_thread(self.app.tunnel.status, False)
        text = (
            "⬆️ بروزرسانی و هسته\n"
            f"هستهٔ تونل: {status.get('core_path') or 'نصب نشده'}\n"
            f"نسخه: {(status.get('last_test') or {}).get('version') or '—'}\n\n"
            "نصب/به‌روزرسانی هسته از منبع رسمی انجام می‌شود و فقط وقتی هسته "
            "در حال اجرا نیست جایگزینی می‌کند."
        )
        await self._show(
            chat_id, message_id, text,
            self._kb([
                [{"text": "⬆️ نصب/به‌روزرسانی هسته", "callback_data": "adm:core:install"}],
                [{"text": "🔙 بازگشت", "callback_data": "adm:home"}],
            ]),
        )

    async def _kill_view(self, chat_id: Any, message_id: Any) -> None:
        stop = self.app.state.is_global_stop()
        text = (
            "🛑 Kill-Switch\n"
            f"وضعیت فعلی: {'⏸ انتشار متوقف است' if stop else '▶️ انتشار فعال است'}\n\n"
            "توقف فوری همهٔ ارسال‌ها را متوقف می‌کند؛ داده‌ها حذف نمی‌شوند."
        )
        rows = [
            [{"text": "🛑 توقف فوری", "callback_data": "adm:kill:on"}],
            [{"text": "▶️ از سرگیری", "callback_data": "adm:kill:off"}],
            [{"text": "🔙 بازگشت", "callback_data": "adm:home"}],
        ]
        await self._show(chat_id, message_id, text, self._kb(rows))
