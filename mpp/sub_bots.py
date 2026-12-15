"""One-click sub-bot builder: token -> verified bot -> live menu -> dispatcher.

The owner pastes a BotFather token once. The service then

1. verifies it with ``getMe`` and stores it encrypted (through
   ``BotAdminService`` / ``CredentialStore``),
2. publishes ``/start``, ``/help``, ``/panel`` and ``/status`` with
   ``setMyCommands`` and leaves webhook mode so long-polling can own updates,
3. renders the editable ReplyKeyboard and InlineKeyboard from the stored JSON
   configuration (buttons, responses, sub-menus and URL actions), and
4. runs a per-bot long-polling thread that answers ``/start``, reply-keyboard
   labels and inline callbacks.

A token is never written to ``config_json``, a response, or a log line. Every
network call is injectable so the routing is tested without touching Telegram.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .admin.bot import (
    HELP_US_BUTTON,
    helper_claim_view,
    helper_finished_text,
    helper_tasks_view,
    helper_waiting_text,
)
from .cooperation import texts as coop_texts
from .customers.payments import ReceiptPending
from .customers.plans import duration_label, plan_emoji
from .database.clock import utcnow
from .database.models import Account, SubBotConfig
from .membership import MembershipGate, gate_reply

log = logging.getLogger(__name__)

Transport = Callable[..., dict[str, Any]]

# ------------------------------------------------------------------ identity
# The official face (welcome text, banner and profile) lives in
# :mod:`mpp.branding`, so the manager bot and every sub-bot greet with one text
# and one picture. The names are re-exported here because the desktop and web
# editors import them from this module.
from .branding import (  # noqa: E402 - the identity this module renders
    BRAND_BANNER_NAME as BRAND_BANNER_NAME,
    BRAND_PHOTO_NAME as BRAND_PHOTO_NAME,
    CAPTION_LIMIT as CAPTION_LIMIT,
    DEFAULT_PROFILE as DEFAULT_PROFILE,
    DEFAULT_WELCOME as DEFAULT_WELCOME,
    OWNER_NAME as OWNER_NAME,
    SUPPORT_HANDLE as SUPPORT_HANDLE,
    SUPPORT_URL as SUPPORT_URL,
    brand_banner_path as brand_banner_path,
    brand_photo_path as brand_photo_path,
    deliver_welcome as deliver_welcome,
    plain_text as plain_text,
)

# Telegram's limits for a bot profile, enforced when the owner edits one.
PROFILE_NAME_MAX = 64
PROFILE_SHORT_MAX = 120
PROFILE_DESCRIPTION_MAX = 512
PROFILE_PHOTO_MAX_BYTES = 5 * 1024 * 1024
PROFILE_PHOTO_ATTACH = "profile_photo"

DEFAULT_GUIDE = (
    "📖 راهنمای گام‌به‌گام سامانه\n\n"
    "۱) خرید اشتراک: از «💎 مشاهده تعرفه‌ها و خرید اشتراک» یکی از پلن‌ها را "
    "انتخاب کن و مبلغ را کارت‌به‌کارت واریز کن.\n"
    "۲) ارسال رسید: تصویر رسید را در همین ربات بفرست؛ رسید برای تایید مدیر "
    "ارسال می‌شود و پس از تایید، اشتراک فعال می‌گردد.\n"
    "۳) اتصال دو ربات اختصاصی: توکن دو ربات BotFather را در پنل ثبت کن تا با "
    "getMe تأیید شوند.\n"
    "۴) کانال مبدأ: ربات را در کانال مبدأ ادمین کن و کانال را ثبت کن تا "
    "پست‌هایش خوانده شود.\n"
    "۵) گروه‌های مقصد: لینک گروه‌ها را اضافه کن و ربات را در آن‌ها ادمین کن؛ "
    "یک ربات نمی‌تواند خودش عضو گروه شود.\n"
    "۶) شروع انتشار: سهمیهٔ روزانه، پلن و وضعیت ربات‌ها را از «⚙️ وضعیت حساب و "
    "ربات‌های من» ببین.\n\n"
    f"پشتیبانی رسمی: {SUPPORT_URL}"
)

BUTTON_ACTIONS = {"text", "menu", "url", "help", "plans", "status"}
# Old shipped buttons; an upgrade replaces them with the official menu.
LEGACY_DEFAULT_BUTTON_IDS = {
    "reply-panel", "reply-status", "reply-help",
    "inline-status", "inline-help", "inline-home",
}
# Bumped whenever the shipped welcome/menu changes; stored bots carry the
# version they were upgraded to, so the migration runs exactly once.
BRANDING_VERSION = 4
# Every sub-bot gets the owner's volunteer flow in its main menu; the button
# is injected into configs saved before this feature existed.
HELPER_BUTTON: dict[str, Any] = {
    "id": "help-us",
    "label": HELP_US_BUTTON,
    "keyboard": "inline",
    "menu": "main",
    "action": "help",
    "target": "",
    "response": "",
}
KEYBOARDS = {"reply", "inline"}
COMMAND_RE = re.compile(r"^[a-z0-9_]{1,32}$")
# Menu and button ids are internal identifiers (never sent as a command), so a
# hyphen is allowed; the shipped defaults (``reply-panel``) rely on it.
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

DEFAULT_CONFIG: dict[str, Any] = {
    "welcome": DEFAULT_WELCOME,
    "profile": dict(DEFAULT_PROFILE),
    "branding_version": BRANDING_VERSION,
    "ai_assistant": False,
    "require_membership": True,
    # The banner is uploaded once; Telegram's file_id is bound to this bot and
    # reused for every later /start. The stamp invalidates it when the JPEG
    # on disk changes.
    "welcome_photo_file_id": "",
    "welcome_photo_stamp": "",
    "commands": [
        {"command": "start", "description": "شروع و نمایش منوی رسمی سامانه"},
        {"command": "plans", "description": "تعرفه‌ها و خرید اشتراک"},
        {"command": "help", "description": "راهنمای گام‌به‌گام استفاده"},
        {"command": "status", "description": "وضعیت حساب و ربات‌های من"},
        {"command": "panel", "description": "نمایش مجدد منوی اصلی"},
    ],
    "menus": [
        {
            "id": "main", "title": "منوی اصلی سامانه",
            "text": "گزینه‌های زیر همیشه در دسترس هستند.",
        },
        {"id": "guide", "title": "📖 راهنما و نحوه استفاده", "text": DEFAULT_GUIDE},
    ],
    "buttons": [
        {
            "id": "reply-panel", "label": "📊 پنل من", "keyboard": "reply",
            "menu": "main", "action": "menu", "target": "main", "response": "",
        },
        {
            "id": "reply-guide", "label": "🧭 راهنما", "keyboard": "reply",
            "menu": "main", "action": "menu", "target": "guide", "response": "",
        },
        {
            "id": "plans", "label": "💎 مشاهده تعرفه‌ها و خرید اشتراک",
            "keyboard": "inline", "menu": "main", "action": "plans",
            "target": "", "response": "",
        },
        {
            "id": "guide", "label": "📖 راهنما و نحوه استفاده",
            "keyboard": "inline", "menu": "main", "action": "menu",
            "target": "guide", "response": "",
        },
        {
            "id": "contact", "label": f"💬 ارتباط مستقیم با {OWNER_NAME}",
            "keyboard": "inline", "menu": "main", "action": "url",
            "target": SUPPORT_URL, "response": "",
        },
        {
            "id": "status", "label": "⚙️ وضعیت حساب و ربات‌های من",
            "keyboard": "inline", "menu": "main", "action": "status",
            "target": "", "response": "",
        },
        {
            "id": "inline-home", "label": "🏠 بازگشت به منو", "keyboard": "inline",
            "menu": "guide", "action": "menu", "target": "main", "response": "",
        },
        dict(HELPER_BUTTON),
    ],
}


def with_helper_button(config: dict[str, Any]) -> bool:
    """Add the volunteer button to an old config; True when it was missing."""
    buttons = config.setdefault("buttons", [])
    if any(button.get("action") == "help" for button in buttons):
        return False
    if not 1 <= len(buttons) < 60:
        return False
    buttons.append(dict(HELPER_BUTTON))
    return True


def sync_default_branding(config: dict[str, Any]) -> bool:
    """Upgrade a stored sub-bot to the official welcome and menu.

    Idempotent: ``branding_version`` records the template a config was moved
    to, so this refuses to run twice (and never fights a later owner edit).
    The welcome, the shipped commands, the ``main``/``guide`` menus, the four
    official inline buttons and the reply keyboard are (re)installed; buttons
    the owner added by hand are kept after them.
    """
    if not isinstance(config, dict):
        return False
    try:
        version = int(config.get("branding_version") or 0)
    except (TypeError, ValueError):
        version = 0
    if version >= BRANDING_VERSION:
        return False

    config["branding_version"] = BRANDING_VERSION
    config["welcome"] = DEFAULT_WELCOME
    config["commands"] = [dict(item) for item in DEFAULT_CONFIG["commands"]]

    menus = [
        item for item in (config.get("menus") or [])
        if isinstance(item, dict) and item.get("id")
    ]
    by_id = {str(item["id"]): item for item in menus}
    for spec in DEFAULT_CONFIG["menus"]:
        if spec["id"] in by_id:
            by_id[spec["id"]]["title"] = spec["title"]
            by_id[spec["id"]]["text"] = spec["text"]
        else:
            menus.append(dict(spec))
    config["menus"] = menus

    official = {spec["id"] for spec in DEFAULT_CONFIG["buttons"]}
    kept = [
        item for item in (config.get("buttons") or [])
        if isinstance(item, dict)
        and str(item.get("id") or "") not in LEGACY_DEFAULT_BUTTON_IDS
        and str(item.get("id") or "") not in official
    ]
    config["buttons"] = [
        json.loads(json.dumps(spec, ensure_ascii=False))
        for spec in DEFAULT_CONFIG["buttons"]
    ] + kept

    # Drop menus the upgrade orphaned (the old "help" menu) but keep every
    # menu the owner's own remaining buttons still point at.
    referenced = {
        str(item.get(key) or "") for item in kept for key in ("menu", "target")
    }
    official_menus = {spec["id"] for spec in DEFAULT_CONFIG["menus"]}
    config["menus"] = [
        item for item in menus
        if str(item["id"]) in official_menus or str(item["id"]) in referenced
    ]
    return True


def load_config(raw: Any) -> tuple[dict[str, Any], bool]:
    """Parse a stored config and upgrade it; ``True`` means it must be saved."""
    config: dict[str, Any] = {}
    try:
        parsed = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    except (TypeError, ValueError):
        parsed = None
    if isinstance(parsed, dict) and parsed:
        config = parsed
    else:
        config = default_config()
    changed = sync_default_branding(config)
    if "require_membership" not in config:
        # The channel gate is on by default, including for bots stored before
        # it existed: a stale config must not open the bot to non-members.
        config["require_membership"] = True
        changed = True
    if not isinstance(config.get("profile"), dict) or not config.get("profile"):
        # A bot stored before the profile feature: give it the official face,
        # not an empty one, and let the next publish push it to Telegram.
        config["profile"] = dict(DEFAULT_PROFILE)
        changed = True
    if "ai_assistant" not in config:
        # Bots built before the switch existed answer with the plain menu until
        # the owner turns the assistant on for them.
        config["ai_assistant"] = False
        changed = True
    if with_helper_button(config):
        changed = True
    return config, changed


class SubBotError(ValueError):
    """Owner-facing validation or Telegram error."""


def ai_enabled(config: dict[str, Any] | None) -> bool:
    """The per-bot switch: only a bot with it on answers through the model."""
    return bool((config or {}).get("ai_assistant"))


def default_config() -> dict[str, Any]:
    return json.loads(json.dumps(DEFAULT_CONFIG, ensure_ascii=False))


def _text(value: Any, field: str, *, maximum: int, allow_empty: bool = False) -> str:
    text = str(value or "").strip()
    if not text and not allow_empty:
        raise SubBotError(f"«{field}» نمی‌تواند خالی باشد.")
    if len(text) > maximum:
        raise SubBotError(f"«{field}» بیش از {maximum} نویسه است.")
    return text


def validate_config(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalise an editable menu; unknown keys never reach the database."""
    if not isinstance(payload, dict):
        raise SubBotError("تنظیمات ربات باید یک شیء JSON باشد.")
    try:
        branding = int(payload.get("branding_version") or BRANDING_VERSION)
    except (TypeError, ValueError):
        branding = BRANDING_VERSION
    profile = payload.get("profile")
    if profile is None:
        profile = dict(DEFAULT_PROFILE)
    if not isinstance(profile, dict):
        raise SubBotError("پروفایل ربات باید از نام، توضیح و عکس تشکیل شود.")
    photo = str(profile.get("photo") or "").strip()
    if len(photo) > 1024:
        raise SubBotError("مسیر عکس پروفایل بیش از ۱۰۲۴ نویسه است.")
    config = {
        "welcome": _text(
            payload.get("welcome"), "پیام خوش‌آمدگویی",
            maximum=CAPTION_LIMIT,
        ),
        "profile": {
            "name": _text(
                profile.get("name") or DEFAULT_PROFILE["name"],
                "نام ربات",
                maximum=PROFILE_NAME_MAX,
            ),
            "short": _text(
                profile.get("short"),
                "توضیح کوتاه پروفایل",
                maximum=PROFILE_SHORT_MAX,
                allow_empty=True,
            ),
            "description": _text(
                profile.get("description"),
                "دربارهٔ ربات",
                maximum=PROFILE_DESCRIPTION_MAX,
                allow_empty=True,
            ),
            "photo": photo,
        },
        "branding_version": branding,
        "ai_assistant": bool(payload.get("ai_assistant")),
        "require_membership": bool(payload.get("require_membership", True)),
        "welcome_photo_file_id": str(
            payload.get("welcome_photo_file_id") or ""
        ).strip()[:512],
        "welcome_photo_stamp": str(
            payload.get("welcome_photo_stamp") or ""
        ).strip()[:64],
        "commands": [],
        "menus": [],
        "buttons": [],
    }

    commands = payload.get("commands") or []
    if not isinstance(commands, list) or len(commands) > 20:
        raise SubBotError("فهرست دستورها باید حداکثر ۲۰ مورد باشد.")
    seen_commands: set[str] = set()
    for item in commands:
        if not isinstance(item, dict):
            raise SubBotError("هر دستور باید command و description داشته باشد.")
        command = str(item.get("command") or "").strip().lstrip("/").lower()
        if not COMMAND_RE.match(command):
            raise SubBotError(
                f"دستور «{command}» معتبر نیست؛ فقط a-z، 0-9 و _ (حداکثر ۳۲)."
            )
        if command in seen_commands:
            raise SubBotError(f"دستور /{command} تکراری است.")
        seen_commands.add(command)
        config["commands"].append(
            {
                "command": command,
                "description": _text(
                    item.get("description"), "توضیح دستور", maximum=256
                ),
            }
        )

    menus = payload.get("menus") or []
    if not isinstance(menus, list) or not 1 <= len(menus) <= 12:
        raise SubBotError("بین ۱ تا ۱۲ منو لازم است.")
    menu_ids: set[str] = set()
    for item in menus:
        if not isinstance(item, dict):
            raise SubBotError("هر منو باید id، title و text داشته باشد.")
        menu_id = str(item.get("id") or "").strip()
        if not ID_RE.match(menu_id):
            raise SubBotError(f"شناسهٔ منوی «{menu_id}» معتبر نیست.")
        if menu_id in menu_ids:
            raise SubBotError(f"منوی «{menu_id}» تکراری است.")
        menu_ids.add(menu_id)
        config["menus"].append(
            {
                "id": menu_id,
                "title": _text(item.get("title"), "عنوان منو", maximum=64),
                "text": _text(item.get("text"), "متن منو", maximum=3000),
            }
        )
    if "main" not in menu_ids:
        raise SubBotError("منوی main الزامی است (نقطهٔ شروع ربات).")

    buttons = payload.get("buttons") or []
    if not isinstance(buttons, list) or len(buttons) > 60:
        raise SubBotError("فهرست دکمه‌ها باید حداکثر ۶۰ مورد باشد.")
    button_ids: set[str] = set()
    for item in buttons:
        if not isinstance(item, dict):
            raise SubBotError("هر دکمه باید label، keyboard و action داشته باشد.")
        button_id = str(item.get("id") or "").strip().lower()
        if not ID_RE.match(button_id):
            raise SubBotError(f"شناسهٔ دکمهٔ «{button_id}» معتبر نیست.")
        if button_id in button_ids:
            raise SubBotError(f"دکمهٔ «{button_id}» تکراری است.")
        button_ids.add(button_id)
        keyboard = str(item.get("keyboard") or "inline").strip()
        if keyboard not in KEYBOARDS:
            raise SubBotError("نوع دکمه باید reply یا inline باشد.")
        action = str(item.get("action") or "text").strip()
        if action not in BUTTON_ACTIONS:
            raise SubBotError(
                "اکشن دکمه باید text، menu، url، plans یا status باشد."
            )
        menu = str(item.get("menu") or "main").strip()
        if menu not in menu_ids:
            raise SubBotError(f"منوی دکمهٔ «{button_id}» وجود ندارد.")
        target = str(item.get("target") or "").strip()
        response = str(item.get("response") or "").strip()
        if action == "menu":
            if target not in menu_ids:
                raise SubBotError(f"زیرمنوی دکمهٔ «{button_id}» وجود ندارد.")
        elif action in {"help", "plans", "status"}:
            # Built-in flows (volunteer, price list, account status): the bot
            # renders them live, so no target or response is needed.
            pass
        elif action == "url":
            if not re.match(r"^https?://", target):
                raise SubBotError(f"آدرس دکمهٔ «{button_id}» باید http(s) باشد.")
        else:
            if not response:
                raise SubBotError(f"پاسخ دکمهٔ «{button_id}» خالی است.")
        if len(response) > 3000:
            raise SubBotError(f"پاسخ دکمهٔ «{button_id}» بیش از ۳۰۰۰ نویسه است.")
        config["buttons"].append(
            {
                "id": button_id,
                "label": _text(item.get("label"), "متن دکمه", maximum=64),
                "keyboard": keyboard,
                "menu": menu,
                "action": action,
                "target": target,
                "response": response,
            }
        )
    return config


def _chunk(items: list[dict[str, Any]], size: int = 2) -> list[list[dict[str, Any]]]:
    return [items[index:index + size] for index in range(0, len(items), size)]


def reply_keyboard(config: dict[str, Any]) -> dict[str, Any] | None:
    labels = [
        {"text": button["label"]}
        for button in config["buttons"]
        if button["keyboard"] == "reply"
    ]
    if not labels:
        return None
    return {"keyboard": _chunk(labels), "resize_keyboard": True}


def inline_keyboard(config: dict[str, Any], menu: str) -> dict[str, Any] | None:
    buttons = [
        button for button in config["buttons"]
        if button["keyboard"] == "inline" and button["menu"] == menu
    ]
    if not buttons:
        return None
    rows: list[list[dict[str, Any]]] = []
    for button in buttons:
        if button["action"] == "url":
            cell = {"text": button["label"], "url": button["target"]}
        else:
            cell = {"text": button["label"], "callback_data": f"sb:{button['id']}"}
        rows.append([cell])
    return {"inline_keyboard": rows}


def plans_view(app) -> tuple[str, dict[str, Any] | None]:
    """The live price list every sub-bot shows behind its plans button.

    Every row is a buy button: the sale happens inside the bot, the receipt is
    sent here and only the owner's approval activates the plan. Nobody has to
    message the support account to buy anymore.
    """
    lines = ["💎 تعرفه‌ها، اشتراک و خرید", ""]
    plans: list[dict[str, Any]] = []
    try:
        plans = [
            plan for plan in app.plans.list_plans(include_inactive=False)
            if plan.get("active")
        ]
    except Exception:
        log.warning("could not read the plans for a sub-bot", exc_info=True)
    rows: list[list[dict[str, Any]]] = []
    if plans:
        for plan in plans[:12]:
            duration = duration_label(int(plan.get("duration_days") or 0))
            suffix = f" — {duration}" if duration else ""
            limit = plan.get("group_limit_fa") or "—"
            price = f"{int(plan.get('price_toman') or 0):,} تومان"
            lines.append(f"• {plan_emoji(plan['code'])} {plan['name']}{suffix}")
            lines.append(f"   ظرفیت گروه: {limit} | {price}")
            rows.append([{
                "text": f"🛒 {plan['name']}"[:64],
                "callback_data": f"sb:buy:{plan['code']}",
            }])
    else:
        lines.append("فهرست تعرفه‌ها هنوز تنظیم نشده است؛ با پشتیبانی رسمی هماهنگ کن.")
    lines += ["", "🛒 برای خرید، روی همان پلن بزن؛ شمارهٔ کارت و مبلغ نمایش داده می‌شود."]
    rows.append([{"text": "💬 پشتیبانی رسمی", "url": SUPPORT_URL}])
    return "\n".join(lines), {"inline_keyboard": rows}


# ------------------------------------------------ in-bot purchase (receipts)
# One waiting receipt per chat: tapping "🛒 <plan>" arms it and the next picture
# is that plan's receipt. Kept in memory like every other chat state here, so a
# restart asks the buyer to tap the plan again instead of guessing a price.
_PAY_PROMPTS: dict[tuple[int, str], dict[str, Any]] = {}
PAY_PROMPT_TTL = 900.0


def arm_payment(account_id: Any, user_id: Any, plan: dict[str, Any]) -> None:
    """Remember that the next picture from this chat is this plan's receipt."""
    user_value = str(user_id or "").strip()
    if not user_value.isdigit():
        return
    _PAY_PROMPTS[(int(account_id or 0), user_value)] = {
        "plan": str(plan.get("code") or ""),
        "amount": int(plan.get("price_toman") or 0),
        "at": time.monotonic(),
    }


def payment_prompt(account_id: Any, user_id: Any) -> dict[str, Any] | None:
    """The armed plan for this chat, or ``None`` when it expired/was never set."""
    key = (int(account_id or 0), str(user_id or "").strip())
    item = _PAY_PROMPTS.get(key)
    if item is None:
        return None
    if time.monotonic() - float(item["at"]) > PAY_PROMPT_TTL:
        _PAY_PROMPTS.pop(key, None)
        return None
    return item


def clear_payment(account_id: Any, user_id: Any) -> None:
    _PAY_PROMPTS.pop((int(account_id or 0), str(user_id or "").strip()), None)


def plan_pay_view(app, plan: dict[str, Any]) -> tuple[str, dict[str, Any], bool]:
    """Card details for one plan; ``True`` when the receipt may be sent."""
    settings: dict[str, Any] = {}
    try:
        settings = app.payments.settings()
    except Exception:  # noqa: BLE001 - a missing card is handled below
        log.warning("could not read the card settings", exc_info=True)
    lines = [f"💳 خرید {plan['name']}", ""]
    configured = bool(settings.get("configured"))
    if configured:
        lines += [
            f"مبلغ: {int(plan.get('price_toman') or 0):,} تومان",
            # LRI/PDI keep the grouped digits left-to-right inside an RTL line;
            # without them Telegram reverses the four groups.
            f"شمارهٔ کارت: \u2066{settings.get('card_number_fa')}\u2069",
            f"صاحب حساب: {settings.get('card_owner')}",
            "",
        ]
        if settings.get("instructions"):
            lines += [str(settings["instructions"]), ""]
        duration = duration_label(int(plan.get("duration_days") or 0))
        lines.append(
            f"ظرفیت گروه: {plan.get('group_limit_fa') or '—'}"
            + (f" | مدت: {duration}" if duration else "")
        )
        lines += [
            "",
            "📸 پس از واریز، تصویر رسید را همین‌جا بفرست.",
            "رسید برای مدیر فرستاده می‌شود و پس از تایید، اشتراک فعال می‌شود.",
        ]
    else:
        lines.append(
            "⚠️ خرید کارت‌به‌کارت هنوز تنظیم نشده است؛ برای هماهنگی با "
            "پشتیبانی رسمی در ارتباط باش."
        )
    markup: dict[str, Any] = {"inline_keyboard": [
        [{"text": "📦 بازگشت به تعرفه‌ها", "callback_data": "sb:plans"}],
        [{"text": "💬 پشتیبانی رسمی", "url": SUPPORT_URL}],
    ]}
    return "\n".join(lines), markup, configured


def receipt_from_message(message: dict[str, Any]) -> tuple[str, str] | None:
    """``(file_id, file_unique_id)`` of a picture sent as a photo or document."""
    photos = message.get("photo") or []
    if photos:
        largest = photos[-1] or {}
        value = str(largest.get("file_id") or "")
        if value:
            return value, str(largest.get("file_unique_id") or "")
        return None
    document = message.get("document") or {}
    if str(document.get("mime_type") or "").startswith("image/"):
        value = str(document.get("file_id") or "")
        if value:
            return value, str(document.get("file_unique_id") or "")
    return None


def handle_receipt_photo(
    app, account_id: Any, chat_id: Any, message: dict[str, Any],
    send: Callable[..., Any], via: str = "",
) -> None:
    """The next picture from a chat that chose a plan becomes its receipt.

    The receipt is stored as ``pending`` and only the owner's decision moves it;
    the customer is told that it was forwarded for review, never that it was
    accepted.
    """
    sender = message.get("from") or {}
    user_id = str(sender.get("id") or "")
    photo = receipt_from_message(message)
    if photo is None or not user_id.isdigit() or app is None:
        return
    back = {"inline_keyboard": [[
        {"text": "📦 تعرفه‌ها", "callback_data": "sb:plans"},
    ]]}  # fmt: skip
    prompt = payment_prompt(account_id, user_id)
    if prompt is None:
        send(
            chat_id,
            "📦 برای ارسال رسید، اول یک پلن را از فهرست تعرفه‌ها انتخاب کن.",
            back,
        )
        return
    full_name = " ".join(
        part for part in (sender.get("first_name"), sender.get("last_name")) if part
    ).strip()
    username = str(sender.get("username") or "")
    try:
        customer = app.payments.ensure_customer(
            user_id, username=username, full_name=full_name
        )
        receipt = app.payments.create_receipt(
            int(customer["id"]), str(prompt["plan"]), int(prompt["amount"]),
            file_id=photo[0], file_unique_id=photo[1],
            chat_id=chat_id, message_id=message.get("message_id") or "",
            telegram_user_id=user_id, telegram_username=username,
            full_name=full_name, actor=f"subbot:{int(account_id or 0)}",
            source_account_id=int(account_id or 0),
        )
    except ReceiptPending:
        clear_payment(account_id, user_id)
        send(
            chat_id,
            "⏳ یک رسید از تو در صف بررسی است؛ تا تعیین وضعیت آن، رسید جدید نفرست.",
            back,
        )
        return
    except Exception as exc:  # noqa: BLE001 - reported to the customer
        log.warning("receipt in sub-bot %s failed", account_id, exc_info=True)
        clear_payment(account_id, user_id)
        send(chat_id, "⚠️ ثبت رسید انجام نشد: " + str(exc)[:200], back)
        return
    clear_payment(account_id, user_id)
    send(
        chat_id,
        "📸 رسید دریافت شد و برای بررسی مدیر فرستاده شد. "
        "به محض تایید، اشتراک فعال می‌شود.",
        {"inline_keyboard": [[
            {"text": "💬 پشتیبانی", "url": SUPPORT_URL},
        ]]},
    )
    admin = getattr(app, "admin_bot", None)
    if admin is not None:
        try:
            admin.send_receipt_card(receipt, via=via)
        except Exception:  # noqa: BLE001 - the receipt row is already stored
            log.warning("could not send the receipt card to the owner", exc_info=True)


def _customer_snapshot(app, telegram_user_id: str) -> dict[str, Any] | None:
    """The caller's own customer row (never another person's), read-only."""
    from .database.models import Customer, SubscriberOnboarding

    try:
        user_id = int(str(telegram_user_id).strip())
    except (TypeError, ValueError):
        return None
    with app.db.session() as session:
        customer = (
            session.query(Customer)
            .filter(Customer.telegram_user_id == str(user_id))
            .first()
        )
        if customer is None:
            return None
        onboarding = (
            session.query(SubscriberOnboarding)
            .filter(SubscriberOnboarding.customer_id == customer.id)
            .first()
        )
        return {
            "code": customer.code,
            "display_name": customer.display_name or "",
            "status": customer.status or "",
            "balance": int(customer.balance or 0),
            "plan_code": customer.plan_code or "",
            "group_limit": int(customer.group_limit or 0),
            "daily_limit": int(customer.daily_limit or 0),
            "daily_used": int(customer.daily_used or 0),
            "slots": [
                (onboarding.slot1_username if onboarding else "") or "",
                (onboarding.slot2_username if onboarding else "") or "",
            ],
        }


from .fa_labels import STATUS_FA


def account_status_view(
    app, user: dict[str, Any] | None,
) -> tuple[str, dict[str, Any] | None]:
    """Quota, plan and bot state for the person talking to this sub-bot."""
    user = user or {}
    user_id = str(user.get("id") or "")
    contact = {
        "inline_keyboard": [[
            {"text": "💬 پشتیبانی رسمی", "url": SUPPORT_URL},
        ]]
    }
    lines = [
        "⚙️ وضعیت حساب و ربات‌های من",
        "",
        "✅ این ربات فعال است و به پیام‌ها پاسخ می‌دهد.",
    ]
    customer = (
        _customer_snapshot(app, user_id)
        if app is not None and user_id.isdigit() else None
    )
    if customer is None:
        lines += [
            "",
            "حساب تلگرام تو هنوز در سامانه ثبت نشده است.",
            "برای فعال‌سازی اشتراک و اتصال ربات‌ها با پشتیبانی رسمی هماهنگ کن:",
            f"🔗 {SUPPORT_URL}",
        ]
        return "\n".join(lines), contact

    plan_name = customer["plan_code"] or "بدون پلن"
    if customer["plan_code"]:
        try:
            plan = app.plans.get(customer["plan_code"])
        except Exception:  # noqa: BLE001 - show the code when the plan is gone
            log.debug("account_status_view: ignored error", exc_info=True)
            plan = None
        if plan:
            plan_name = plan.get("name") or plan_name

    limit = customer["group_limit"]
    daily = customer["daily_limit"]
    lines += [
        "",
        f"👤 کد مشتری: {customer['code']}",
        f"📦 پلن: {plan_name}",
        "🎯 سقف گروه: " + ("نامحدود" if not limit else f"{limit:,} گروه"),
        "📊 سهمیهٔ امروز: "
        + ("نامحدود" if not daily else f"{customer['daily_used']:,} از {daily:,}"),
        f"💳 اعتبار: {customer['balance']:,}",
    ]
    bots = [f"@{name}" for name in customer["slots"] if name]
    lines.append("🤖 ربات‌های اختصاصی: " + ("، ".join(bots) if bots else "ثبت نشده"))
    lines.append(
        "وضعیت اشتراک: "
        + STATUS_FA.get(customer["status"], customer["status"] or "نامشخص")
    )
    return "\n".join(lines), contact


class SubBotService:
    """CRUD + keyboards + a daemon long-polling thread per enabled sub-bot."""

    def __init__(self, app, transport: Callable[[int], Transport] | None = None) -> None:
        self.app = app
        self._transport_factory = transport
        self._lock = threading.RLock()
        self._engines: dict[int, tuple[threading.Thread, threading.Event]] = {}
        self._reply_counters: dict[int, int] = {}

    # ----------------------------------------------------------------- transport

    def _transport(self, account_id: int) -> Transport | None:
        if self._transport_factory is not None:
            return self._transport_factory(account_id)
        token = self.app.credentials.get_bot_token(int(account_id))
        if not token:
            return None
        from .platforms.telegram_bot import TelegramBotAdapter

        telegram = self.app.config.telegram
        proxy = self.app.config.proxy
        adapter = TelegramBotAdapter(
            token,
            telegram.api_base,
            proxy_url=telegram.proxy_url,
            require_proxy=bool(proxy.enabled and proxy.required),
            proxy_host=proxy.host,
            proxy_port=proxy.socks_port if proxy.kind == "socks5" else proxy.http_port,
        )
        self.app.register_secret(token)

        def call(
            method: str,
            fields: dict[str, Any] | None = None,
            files: list[tuple[str, str, bytes, str]] | None = None,
        ) -> dict[str, Any]:
            return adapter._request(method, fields or {}, files=files)

        return call

    # --------------------------------------------------------------------- reads

    def _config(self, session, account_id: int) -> dict[str, Any]:
        row = (
            session.query(SubBotConfig)
            .filter(SubBotConfig.account_id == int(account_id))
            .first()
        )
        if row is None:
            raise SubBotError("ربات زیرمجموعه پیدا نشد.")
        config, changed = load_config(row.config_json)
        if changed:
            # Persist once so the editor, the keyboard and Telegram agree.
            row.config_json = json.dumps(config, ensure_ascii=False)
            row.updated_at = utcnow()
            session.commit()
        return config

    def list_bots(self) -> list[dict[str, Any]]:
        with self.app.db.session() as session:
            rows = (
                session.query(SubBotConfig)
                .order_by(SubBotConfig.id)
                .all()
            )
            accounts = {
                int(row.id): row
                for row in session.query(Account)
                .filter(Account.id.in_([row.account_id for row in rows] or [0]))
                .all()
            }
            result = []
            for row in rows:
                account = accounts.get(int(row.account_id))
                config, _changed = load_config(row.config_json)
                result.append(
                    {
                        "account_id": int(row.account_id),
                        "label": account.label if account is not None else "",
                        "username": row.username or "",
                        "bot_id": row.bot_id or "",
                        "enabled": bool(row.enabled and (account is None or account.enabled)),
                        "ai_enabled": ai_enabled(config),
                        "config": config,
                        "menu_count": len(config.get("menus") or []),
                        "button_count": len(config.get("buttons") or []),
                        "last_error": row.last_error or "",
                        "last_poll_at": row.last_poll_at.isoformat() if row.last_poll_at else "",
                        "running": self._is_running(int(row.account_id)),
                        "replies": self._recent_replies(int(row.account_id)),
                    }
                )
            return result

    def _recent_replies(self, account_id: int) -> int:
        return self._reply_counters.get(account_id, 0)

    # -------------------------------------------------- hybrid (cloud) bridge

    def config_for(self, account_id: int) -> dict[str, Any]:
        """The live menu config of one sub-bot (used by a cloud-delivered job)."""
        with self.app.db.session() as session:
            return self._config(session, int(account_id))

    def transport_for(self, account_id: int) -> Transport | None:
        return self._transport(int(account_id))

    def username_for(self, account_id: int) -> str:
        with self.app.db.session() as session:
            row = (
                session.query(SubBotConfig)
                .filter(SubBotConfig.account_id == int(account_id))
                .first()
            )
            return (row.username or "") if row is not None else ""

    def send_to(
        self, account_id: int, chat_id: Any, text: str,
        markup: dict[str, Any] | None = None,
    ) -> bool:
        """One message through this bot, for a decision the buyer must see.

        A customer of a sub-bot may never have opened the manager bot, so the
        approval/rejection is delivered by the bot they actually talk to.
        """
        transport = self._transport(int(account_id))
        if transport is None:
            return False
        fields: dict[str, Any] = {"chat_id": chat_id, "text": str(text)[:4096]}
        if markup:
            fields["reply_markup"] = markup
        try:
            reply = transport("sendMessage", fields)
        except Exception:  # noqa: BLE001 - the manager bot may still reach them
            log.warning("could not notify a sub-bot customer", exc_info=True)
            return False
        return bool(isinstance(reply, dict) and reply.get("ok"))

    # -------------------------------------------------------------------- write

    def _audit(self, action: str, account_id: int, detail: dict[str, Any]) -> None:
        try:
            self.app.state.audit("manager", action, "sub_bot", account_id, detail)
        except Exception:  # noqa: BLE001 - audit must not break the builder
            log.warning("could not audit sub-bot action %s", action)

    def create(self, name: str, token: str) -> dict[str, Any]:
        token = (token or "").strip()
        if not token:
            raise SubBotError("توکن ربات را وارد کنید.")
        result = self.app.bots.add(name, token)
        account_id = int(result["id"])
        if not result.get("verified"):
            self.app.bots.remove(account_id)
            raise SubBotError(
                "توکن تأیید نشد: "
                + (result.get("error") or "پاسخ معتبری از getMe نیامد.")
            )
        with self.app.db.session() as session:
            row = session.query(SubBotConfig).filter(
                SubBotConfig.account_id == account_id
            ).first()
            if row is None:
                row = SubBotConfig(account_id=account_id)
                session.add(row)
            row.bot_id = ""
            row.username = str(result.get("username") or "")
            row.enabled = True
            config = default_config()
            row.config_json = json.dumps(config, ensure_ascii=False)
            row.last_error = None
            session.commit()

        applied = self._publish(account_id)
        self.start(account_id)
        self._audit(
            "sub_bot_created",
            account_id,
            {"username": row_username(result), "published": applied["ok"]},
        )
        return {"account_id": account_id, "username": row_username(result), **applied}

    def save(self, account_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        config = self._preserve_ai_switch(payload, account_id)
        with self.app.db.session() as session:
            row = (
                session.query(SubBotConfig)
                .filter(SubBotConfig.account_id == int(account_id))
                .first()
            )
            if row is None:
                raise SubBotError("ربات زیرمجموعه پیدا نشد.")
            row.config_json = json.dumps(config, ensure_ascii=False)
            row.updated_at = utcnow()
            session.commit()
        applied = self._publish(account_id)
        self._audit(
            "sub_bot_saved",
            int(account_id),
            {"menus": len(config["menus"]), "buttons": len(config["buttons"])},
        )
        return {"account_id": int(account_id), "config": config, **applied}

    def sync_branding(
        self, account_id: int | None = None, *, publish: bool = True,
    ) -> dict[str, Any]:
        """Upgrade stored sub-bots to the official welcome and menu.

        Idempotent: only configs whose ``branding_version`` is behind are
        rewritten. Every connected bot is republished afterwards, so the same
        press also stamps the official profile (and the avatar the install was
        missing) onto bots that were already up to date.
        """
        upgraded: list[int] = []
        failed: list[dict[str, Any]] = []
        with self.app.db.session() as session:
            query = session.query(SubBotConfig)
            if account_id is not None:
                query = query.filter(SubBotConfig.account_id == int(account_id))
            rows = query.order_by(SubBotConfig.id).all()
            if account_id is not None and not rows:
                raise SubBotError("ربات زیرمجموعه پیدا نشد.")
            for row in rows:
                config, changed = load_config(row.config_json)
                if not changed:
                    continue
                try:
                    config = validate_config(config)
                except SubBotError as exc:
                    failed.append(
                        {"account_id": int(row.account_id), "error": str(exc)}
                    )
                    continue
                row.config_json = json.dumps(config, ensure_ascii=False)
                row.updated_at = utcnow()
                upgraded.append(int(row.account_id))
            session.commit()

        republished: list[int] = []
        if publish:
            with self.app.db.session() as session:
                bot_ids = [
                    int(row.account_id)
                    for row in session.query(SubBotConfig.account_id)
                    .order_by(SubBotConfig.id)
                    .all()
                ]
            for bot_id in bot_ids:
                try:
                    if self._publish(bot_id).get("ok"):
                        republished.append(bot_id)
                except Exception:  # noqa: BLE001 - the stored upgrade stands
                    log.warning(
                        "could not republish sub-bot %s after the branding upgrade",
                        bot_id,
                    )
        if upgraded:
            self._audit(
                "sub_bot_branding_synced",
                upgraded[0],
                {"upgraded": upgraded, "failures": len(failed)},
            )
        return {
            "ok": not failed,
            "upgraded": upgraded,
            "failed": failed,
            "republished": republished,
        }

    def set_enabled(self, account_id: int, enabled: bool) -> dict[str, Any]:
        with self.app.db.session() as session:
            row = (
                session.query(SubBotConfig)
                .filter(SubBotConfig.account_id == int(account_id))
                .first()
            )
            if row is None:
                raise SubBotError("ربات زیرمجموعه پیدا نشد.")
            row.enabled = bool(enabled)
            session.commit()
        self.app.bots.toggle(int(account_id), bool(enabled))
        if enabled:
            self.start(int(account_id))
        else:
            self.stop(int(account_id))
        self._audit("sub_bot_toggled", int(account_id), {"enabled": bool(enabled)})
        return {"account_id": int(account_id), "enabled": bool(enabled)}

    def _preserve_ai_switch(
        self, payload: dict[str, Any], account_id: int
    ) -> dict[str, Any]:
        """Validate an edited menu without losing the assistant switch.

        The web editor predates the switch and sends only its own fields, so a
        missing key keeps the stored value instead of turning the assistant off.
        """
        merged = dict(payload) if isinstance(payload, dict) else {}
        if "ai_assistant" not in merged:
            try:
                with self.app.db.session() as session:
                    previous = self._config(session, int(account_id))
                merged["ai_assistant"] = bool(previous.get("ai_assistant"))
            except SubBotError:
                merged["ai_assistant"] = False
        return validate_config(merged)

    def set_ai_enabled(self, account_id: int, enabled: bool) -> dict[str, Any]:
        """Turn the assistant on/off for one sub-bot; the rest keep the menu."""
        with self.app.db.session() as session:
            row = (
                session.query(SubBotConfig)
                .filter(SubBotConfig.account_id == int(account_id))
                .first()
            )
            if row is None:
                raise SubBotError("ربات زیرمجموعه پیدا نشد.")
            config, _changed = load_config(row.config_json)
            config["ai_assistant"] = bool(enabled)
            row.config_json = json.dumps(config, ensure_ascii=False)
            row.updated_at = utcnow()
            session.commit()
        self._audit(
            "sub_bot_ai_toggled", int(account_id), {"ai_assistant": bool(enabled)}
        )
        return {"account_id": int(account_id), "ai_enabled": bool(enabled)}

    def remove(self, account_id: int) -> bool:
        self.stop(int(account_id))
        with self.app.db.session() as session:
            row = (
                session.query(SubBotConfig)
                .filter(SubBotConfig.account_id == int(account_id))
                .first()
            )
            if row is None:
                raise SubBotError("ربات زیرمجموعه پیدا نشد.")
            session.delete(row)
            session.commit()
        removed = self.app.bots.remove(int(account_id))
        self._audit("sub_bot_removed", int(account_id), {})
        return removed

    # --------------------------------------------------------------- publishing

    def _publish(self, account_id: int) -> dict[str, Any]:
        """Set commands, drop a webhook, stamp the official face, report truth."""
        transport = self._transport(account_id)
        if transport is None:
            return {"ok": False, "error": "توکن ذخیره نشده است."}
        with self.app.db.session() as session:
            config = self._config(session, account_id)
        try:
            transport(
                "setMyCommands",
                {"commands": config.get("commands") or []},
            )
            transport("deleteWebhook", {"drop_pending_updates": False})
        except Exception as exc:  # noqa: BLE001 - surfaced to the owner
            message = f"{type(exc).__name__}: {exc}"[:300]
            self._store_error(account_id, message)
            return {"ok": False, "error": message}
        profile = self._apply_profile(account_id, transport=transport, config=config)
        if not profile["ok"]:
            self._store_error(account_id, profile["error"])
            return {"ok": False, "error": profile["error"], "profile": profile}
        # A refused picture is reported in ``error`` but never fails the publish:
        # the commands, the name, the bio and the about already landed.
        self._store_error(account_id, profile.get("photo_error") or None)
        return {
            "ok": True,
            "error": profile.get("photo_error") or "",
            "profile": profile,
        }

    def _apply_profile(
        self,
        account_id: int,
        *,
        transport: Transport | None = None,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Write the owner's profile onto the bot: name, bio, about and picture.

        A bot that just became ours should never keep the name or picture its
        previous owner left in BotFather. Name/bio/about are always written, and
        the picture is the owner's JPEG or the shipped avatar (Telegram will not
        accept a reused file_id for a profile photo, so it is re-uploaded).
        """
        transport = transport or self._transport(account_id)
        if transport is None:
            return {"ok": False, "error": "توکن ذخیره نشده است.", "applied": []}
        if config is None:
            with self.app.db.session() as session:
                config = self._config(session, account_id)
        profile = config.get("profile") if isinstance(config, dict) else None
        if not isinstance(profile, dict):
            profile = dict(DEFAULT_PROFILE)
        name = str(profile.get("name") or DEFAULT_PROFILE["name"]).strip()
        short = str(profile.get("short") or "").strip()
        description = str(profile.get("description") or "").strip()
        applied: list[str] = []
        try:
            transport("setMyName", {"name": name[:PROFILE_NAME_MAX]})
            applied.append("setMyName")
            transport(
                "setMyShortDescription",
                {"short_description": short[:PROFILE_SHORT_MAX]},
            )
            applied.append("setMyShortDescription")
            transport(
                "setMyDescription",
                {"description": description[:PROFILE_DESCRIPTION_MAX]},
            )
            applied.append("setMyDescription")
        except Exception as exc:  # noqa: BLE001 - surfaced to the owner
            message = f"{type(exc).__name__}: {exc}"[:300]
            return {"ok": False, "error": message, "applied": applied}
        # The picture is the shipped avatar unless the owner picked another; a
        # JPEG the disk or Telegram refuses is reported without undoing the
        # name, bio and about that already landed.
        photo_error = ""
        photo_path = str(profile.get("photo") or "").strip() or brand_photo_path(
            self.app, account_id
        )
        if photo_path:
            try:
                filename, content = _profile_photo(photo_path)
                transport(
                    "setMyProfilePhoto",
                    {
                        "photo": json.dumps(
                            {"type": "static",
                             "photo": f"attach://{PROFILE_PHOTO_ATTACH}"},
                            separators=(",", ":"),
                        )
                    },
                    files=[
                        (PROFILE_PHOTO_ATTACH, filename, content, "image/jpeg")
                    ],
                )
                applied.append("setMyProfilePhoto")
            except Exception as exc:  # noqa: BLE001 - the text already landed
                photo_error = f"{type(exc).__name__}: {exc}"[:300]
        return {
            "ok": True,
            "error": photo_error,
            "applied": applied,
            "photo_error": photo_error,
        }

    def apply_profile(self, account_id: int | None = None) -> dict[str, Any]:
        """Re-apply the stored profile, for one bot or for every sub-bot."""
        with self.app.db.session() as session:
            query = session.query(SubBotConfig).order_by(SubBotConfig.id)
            if account_id is not None:
                query = query.filter(
                    SubBotConfig.account_id == int(account_id)
                )
            bot_ids = [int(row.account_id) for row in query.all()]
        if account_id is not None and not bot_ids:
            raise SubBotError("ربات زیرمجموعه پیدا نشد.")
        results: list[dict[str, Any]] = []
        for bot_id in bot_ids:
            outcome = self._apply_profile(bot_id)
            results.append({"account_id": bot_id, **outcome})
        failed = [item for item in results if not item["ok"]]
        if failed:
            self._store_error(int(failed[0]["account_id"]), failed[0]["error"])
        if results:
            self._audit(
                "sub_bot_profile_applied",
                int(results[0]["account_id"]),
                {"bots": len(results), "failed": len(failed)},
            )
        return {
            "ok": not failed,
            "applied": [item for item in results if item["ok"]],
            "failed": failed,
            "error": failed[0]["error"] if failed else "",
        }

    def _remember_welcome_photo(
        self, account_id: int, file_id: str, stamp: str
    ) -> None:
        """Persist the banner's per-bot file_id so /start stops re-uploading."""
        if not str(file_id or "").strip():
            return
        try:
            with self.app.db.session() as session:
                row = (
                    session.query(SubBotConfig)
                    .filter(SubBotConfig.account_id == int(account_id))
                    .first()
                )
                if row is None:
                    return
                config, _changed = load_config(row.config_json)
                config["welcome_photo_file_id"] = str(file_id)
                config["welcome_photo_stamp"] = str(stamp or "")
                row.config_json = json.dumps(config, ensure_ascii=False)
                row.updated_at = utcnow()
                session.commit()
        except Exception:  # noqa: BLE001 - the next /start simply retries
            log.warning("could not remember the welcome photo file_id", exc_info=True)

    def _store_error(self, account_id: int, message: str | None) -> None:
        with self.app.db.session() as session:
            row = (
                session.query(SubBotConfig)
                .filter(SubBotConfig.account_id == int(account_id))
                .first()
            )
            if row is not None:
                row.last_error = message
                session.commit()

    # --------------------------------------------------------------------- live

    def _is_running(self, account_id: int) -> bool:
        with self._lock:
            item = self._engines.get(int(account_id))
            return bool(item and item[0].is_alive())

    def start(self, account_id: int) -> bool:
        account_id = int(account_id)
        with self._lock:
            if self._is_running(account_id):
                return True
            stop = threading.Event()
            thread = threading.Thread(
                target=self._loop,
                args=(account_id, stop),
                name=f"mpp-subbot-{account_id}",
                daemon=True,
            )
            self._engines[account_id] = (thread, stop)
            thread.start()
            return True

    def stop(self, account_id: int) -> None:
        with self._lock:
            item = self._engines.pop(int(account_id), None)
        if item is not None:
            item[1].set()

    def stop_all(self) -> None:
        with self._lock:
            engines = list(self._engines.items())
        for account_id, _item in engines:
            self.stop(account_id)
        deadline = time.monotonic() + 2.0
        for account_id, (thread, _stop) in engines:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
            if thread.is_alive():
                log.warning("sub-bot %s did not stop within 2s", account_id)

    def start_enabled(self) -> int:
        """Start polling for every enabled sub-bot (after restart or first load)."""
        started = 0
        with self.app.db.session() as session:
            rows = session.query(SubBotConfig).filter(SubBotConfig.enabled.is_(True)).all()
            ids = [int(row.account_id) for row in rows]
        for account_id in ids:
            if self._is_running(account_id):
                continue
            if self._transport(account_id) is None:
                continue
            if self.start(account_id):
                started += 1
        return started

    def run_enabled(self) -> dict[str, Any]:
        """Restart every enabled poller and report what is actually running.

        The console's "run bots" button uses this after a network change: a
        thread can stay alive while its last poll failed, so simply calling
        ``start_enabled`` would not clear a stuck token/proxy state.
        """
        self.stop_all()
        started = self.start_enabled()
        rows = self.list_bots()
        running = [row for row in rows if row.get("running")]
        errors = [
            f"{row.get('label') or row.get('username') or row.get('account_id')}: "
            f"{row['last_error']}"
            for row in rows
            if not row.get("running") and row.get("last_error")
        ]
        return {
            "ok": bool(running),
            "started": started,
            "running": len(running),
            "total": len(rows),
            "errors": errors[:5],
        }

    # ------------------------------------------------------------- poll offsets

    def _offset_key(self, account_id: int) -> str:
        return f"subbot:{int(account_id)}:offset"

    def _stored_offset(self, account_id: int) -> int:
        """Resume where this bot stopped, so a restart never re-answers old
        messages or replays old button presses."""
        from .database.models import Setting

        try:
            with self.app.db.session() as session:
                row = session.get(Setting, self._offset_key(account_id))
                if row is None:
                    return 0
                return int(json.loads(row.value_json) or 0)
        except Exception:  # noqa: BLE001 - a bad row must not stop polling
            log.debug("_stored_offset: ignored error", exc_info=True)
            return 0

    def _save_offset(self, account_id: int, offset: int) -> None:
        from .database.models import Setting

        try:
            with self.app.db.session() as session:
                key = self._offset_key(account_id)
                row = session.get(Setting, key)
                payload = json.dumps(int(offset))
                if row is None:
                    session.add(Setting(key=key, value_json=payload))
                else:
                    row.value_json = payload
                    row.updated_at = utcnow()
                session.commit()
        except Exception:
            log.debug("could not persist the sub-bot offset", exc_info=True)

    def _loop(self, account_id: int, stop: threading.Event) -> None:
        transport = self._transport(account_id)
        if transport is None:
            return
        with self.app.db.session() as session:
            row = (
                session.query(SubBotConfig)
                .filter(SubBotConfig.account_id == account_id)
                .first()
            )
            bot_username = (row.username or "") if row is not None else ""
        offset = self._stored_offset(account_id)
        gate = MembershipGate(transport)
        poll_timeout = int(
            getattr(self.app.config.telegram, "update_poll_timeout", 10) or 10
        )
        while not stop.is_set():
            hybrid = getattr(self.app, "hybrid", None)
            if hybrid is not None and hybrid.cloud_manages(account_id):
                # The Worker webhook owns these updates: polling the same token
                # would fight it (Telegram answers 409 to one of the two).
                stop.wait(3)
                continue
            try:
                with self.app.db.session() as session:
                    config = self._config(session, account_id)
                    enabled = bool(
                        session.query(SubBotConfig)
                        .filter(SubBotConfig.account_id == account_id)
                        .first()
                        .enabled
                    )
                if not enabled:
                    stop.wait(2)
                    continue
                payload = transport(
                    "getUpdates",
                    {"offset": offset, "timeout": poll_timeout, "limit": 100,
                     "allowed_updates": ["message", "callback_query", "channel_post"]},
                )
                updates = (payload.get("result") or []) if payload.get("ok") else []
                for update in updates:
                    try:
                        offset = max(offset, int(update.get("update_id") or 0) + 1)
                        if "channel_post" in update and self.app is not None:
                            # A source channel whose admin is this sub-bot must
                            # keep feeding the same forwarding queue, exactly
                            # like the manager bot does.
                            self.app.bot_collector.record_update(update)
                            self._save_offset(account_id, offset)
                            continue
                        replies = handle_update(
                            config, update, transport,
                            app=self.app, account_id=account_id,
                            bot_username=bot_username, gate=gate,
                            save_welcome_photo=(
                                lambda file_id, stamp: self._remember_welcome_photo(
                                    account_id, file_id, stamp
                                )
                            ),
                        )
                        if replies:
                            self._reply_counters[account_id] = (
                                self._reply_counters.get(account_id, 0) + len(replies)
                            )
                        self._save_offset(account_id, offset)
                    except Exception:  # one bad update is isolated
                        log.warning(
                            "sub-bot %s could not handle one update", account_id,
                            exc_info=True,
                        )
                with self.app.db.session() as session:
                    row = (
                        session.query(SubBotConfig)
                        .filter(SubBotConfig.account_id == account_id)
                        .first()
                    )
                    if row is not None:
                        row.last_poll_at = utcnow()
                        row.last_error = None
                        session.commit()
                if not updates:
                    stop.wait(0.5)
            except Exception as exc:  # noqa: BLE001 - retried with backoff
                self._store_error(account_id, f"{type(exc).__name__}: {exc}"[:300])
                stop.wait(3)


def row_username(result: dict[str, Any]) -> str:
    return str(result.get("username") or "")


def _profile_photo(path: str) -> tuple[str, bytes]:
    """Read the configured JPEG, or explain why Telegram cannot use it."""
    file = Path(path).expanduser()
    if not file.is_file():
        raise SubBotError(f"عکس پروفایل پیدا نشد: {path}")
    if file.suffix.lower() not in {".jpg", ".jpeg"}:
        raise SubBotError("عکس پروفایل باید فایل JPG باشد.")
    content = file.read_bytes()
    if len(content) > PROFILE_PHOTO_MAX_BYTES:
        raise SubBotError("حجم عکس پروفایل باید کمتر از ۵ مگابایت باشد.")
    return file.name, content


def handle_update(
    config: dict[str, Any],
    update: dict[str, Any],
    call: Transport,
    *,
    app: Any | None = None,
    account_id: int | None = None,
    bot_username: str = "",
    gate: MembershipGate | None = None,
    save_welcome_photo: Callable[[str, str], None] | None = None,
) -> list[dict[str, Any]]:
    """Route one Telegram update and return the Bot API calls it performed."""
    sent: list[dict[str, Any]] = []

    def send(
        chat_id: Any, text: str, markup: dict[str, Any] | None = None,
        parse_mode: str = "",
    ) -> None:
        fields: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:4096],
            "disable_web_page_preview": True,
        }
        if markup:
            fields["reply_markup"] = markup
        if parse_mode:
            fields["parse_mode"] = parse_mode
        call("sendMessage", fields)
        sent.append(fields)

    def send_welcome(chat_id: Any, markup: dict[str, Any] | None) -> None:
        """The banner with the welcome text as its caption, or text alone.

        The JPEG is uploaded once; afterwards every /start reuses the bot's
        own ``file_id`` (one small JSON call instead of a multipart upload).
        A missing/unreadable banner must never cost the customer the menu, so
        the photo path falls back to a plain HTML message on any failure.
        """
        delivered = deliver_welcome(
            call, chat_id, app=app, text=config["welcome"], markup=markup,
            file_id=str(config.get("welcome_photo_file_id") or ""),
            stamp=str(config.get("welcome_photo_stamp") or ""),
            save=save_welcome_photo,
            key=f"sub:{account_id}" if account_id is not None else "",
        )
        if not delivered:
            # No picture, or Telegram refused it: the customer still gets the
            # very same HTML, inline links included.
            try:
                send(chat_id, config["welcome"], markup, parse_mode="HTML")
            except Exception:  # noqa: BLE001 - a broken tag must not lose it
                log.debug("welcome HTML was refused; sending plain text", exc_info=True)
                send(chat_id, plain_text(config["welcome"]), markup)

    def menu_view(menu_id: str) -> tuple[str, dict[str, Any] | None]:
        menu = next(
            (item for item in config["menus"] if item["id"] == menu_id),
            {"title": "", "text": ""},
        )
        markup = inline_keyboard(config, menu_id)
        return f"{menu['title']}\n{menu['text']}".strip(), markup

    def perform(
        chat_id: Any, button: dict[str, Any], user: dict[str, Any] | None = None,
    ) -> None:
        action = button["action"]
        if action == "menu":
            text, markup = menu_view(button["target"])
            send(chat_id, text, markup)
        elif action == "url":
            send(chat_id, f"{button['label']}\n{button['target']}")
        elif action == "plans":
            text, markup = plans_view(app)
            send(chat_id, text, markup)
        elif action == "status":
            text, markup = account_status_view(app, user)
            send(chat_id, text, markup)
        elif action == "help":
            # The cooperation module: one group per request, real verification.
            text, markup = coop_texts.welcome_view()
            send(chat_id, text, markup)
        else:
            send(chat_id, button["response"])

    def cooperation_callback(data: str, callback: dict[str, Any]) -> None:
        """The cooperation module inside a sub-bot (same service, same rules)."""
        service = getattr(app, "cooperation", None) if app is not None else None
        user = callback.get("from") or {}
        user_id = str(user.get("id") or "")
        chat_id = ((callback.get("message") or {}).get("chat") or {}).get("id")
        if service is None or chat_id is None or not user_id.isdigit():
            send(chat_id, "برای ثبت همکاری دوباره /start را بزن.")
            return
        if data == "co:menu":
            text, markup = coop_texts.welcome_view()
            send(chat_id, text, markup)
            return
        if data == "co:guide":
            text, markup = coop_texts.guide_view(service.active_bot_profiles())
            send(chat_id, text, markup)
            return
        if data == "co:finish":
            outcome = service.finish_flow(user_id)
            text, markup = coop_texts.finished_view(
                int(outcome.get("done") or 0), int(outcome.get("released") or 0)
            )
            send(chat_id, text, markup)
            return
        if data == "co:contact":
            text, markup = coop_texts.contact_view()
            send(chat_id, text, markup)
            return
        if data == "co:history":
            rows = service.helper_history(user_id)
            text, markup = coop_texts.history_view(rows)
            send(chat_id, text, markup)
            return
        if data.startswith("co:reject:"):
            try:
                outcome = service.reject_group(
                    user_id, int(data.rsplit(":", 1)[-1])
                )
            except (TypeError, ValueError) as exc:
                send(chat_id, f"ثبت نشد: {exc}")
                return
            text, markup = coop_texts.rejected_view(outcome)
            send(chat_id, text, markup)
            return
        if data.startswith("co:ok:"):
            try:
                outcome = service.submit_done(
                    user_id, int(data.rsplit(":", 1)[-1]),
                    verifier=getattr(app, "cooperation_verifier", None),
                )
            except (TypeError, ValueError) as exc:
                send(chat_id, f"ثبت نشد: {exc}")
                return
            text, markup = coop_texts.result_view(outcome)
            send(chat_id, text, markup)
            return
        full_name = " ".join(
            part for part in (user.get("first_name"), user.get("last_name")) if part
        ).strip()
        try:
            outcome = service.request_task(
                user_id, next_task=data == "co:next",
                username=str(user.get("username") or ""),
                full_name=full_name, actor="helper",
            )
        except (TypeError, ValueError) as exc:
            send(chat_id, f"ثبت نشد: {exc}")
            return
        state = str(outcome.get("state") or "")
        if state == "task":
            text, markup = coop_texts.task_view(outcome["task"])
        elif state == "open":
            text, markup = coop_texts.waiting_view(outcome["task"])
        elif state == "cooldown":
            text, markup = coop_texts.cooldown_view(int(outcome.get("seconds") or 3))
        elif state == "no_bots":
            text, markup = coop_texts.no_bots_view()
        else:
            text, markup = coop_texts.no_task_view(service.stats())
        send(chat_id, text, markup)

    def helper_callback(data: str, callback: dict[str, Any]) -> None:
        """The same HELP-2026 volunteer flow as the owner's manager bot."""
        helpers = getattr(app, "helpers", None) if app is not None else None
        user = callback.get("from") or {}
        user_id = str(user.get("id") or "")
        chat_id = ((callback.get("message") or {}).get("chat") or {}).get("id")
        if helpers is None or chat_id is None or not user_id.isdigit():
            send(chat_id, "برای ثبت همکاری دوباره /start را بزن.")
            return
        if data.startswith("h:done:"):
            try:
                outcome = helpers.submit_claim(
                    user_id, int(data.split(":")[2]), checker=app,
                    account_id=account_id, bot_username=bot_username,
                )
            except (TypeError, ValueError) as exc:
                send(chat_id, f"ثبت نشد: {exc}")
            else:
                text, markup = helper_claim_view(outcome)
                send(chat_id, text, markup)
            return
        full_name = " ".join(
            part for part in (user.get("first_name"), user.get("last_name")) if part
        ).strip()
        helper = helpers.register(
            user_id,
            username=str(user.get("username") or ""),
            full_name=full_name,
            actor="helper",
        )
        tasks = helpers.open_tasks(helper["id"], account_id=account_id)
        if data == "h:more" and tasks:
            send(chat_id, helper_waiting_text(len(tasks)))
            return
        if not tasks and account_id:
            helpers.assign_batch(
                helper["id"], actor="helper",
                account_id=account_id, bot_username=bot_username,
            )
            tasks = helpers.open_tasks(helper["id"], account_id=account_id)
        if tasks:
            text, markup = helper_tasks_view(
                tasks, helper["promo_code"], fallback_bot_username=bot_username
            )
        else:
            # Nothing is left to add: the reference code is the reward now.
            text, markup = helper_finished_text(), None
        send(chat_id, text, markup)
        if helper.get("created") and app is not None:
            label = full_name or (f"@{user['username']}" if user.get("username") else user_id)
            note = f"🤝 همکار جدید: {label} (id {user_id}) | {len(tasks)} وظیفه"
            for admin_id in getattr(app.config.telegram, "admin_ids", None) or []:
                send(admin_id, note)

    callback = update.get("callback_query")
    if callback:
        data = str(callback.get("data") or "")
        chat_id = ((callback.get("message") or {}).get("chat") or {}).get("id")
        call("answerCallbackQuery", {"callback_query_id": callback.get("id", "")})
        if chat_id is None:
            return sent
        gate_user = str((callback.get("from") or {}).get("id") or "")
        if (
            gate is not None
            and config.get("require_membership", True)
            and gate_user.isdigit()
        ):
            if data == "join:check":
                # The tap itself is the refresh; a cached "not yet" would trap
                # a user who joined one second ago.
                if gate.check(gate_user, refresh=True):
                    body, inline = menu_view("main")
                    send(chat_id, body, inline)
                else:
                    text, markup = gate_reply()
                    send(chat_id, text, markup)
                return sent
            if gate.check(gate_user) is False:
                text, markup = gate_reply()
                send(chat_id, text, markup)
                return sent
        if data.startswith("co:"):
            cooperation_callback(data, callback)
            return sent
        if data.startswith("h:"):
            helper_callback(data, callback)
            return sent
        if data == "sb:plans":
            body, markup = plans_view(app)
            send(chat_id, body, markup)
            return sent
        if data.startswith("sb:buy:") and app is not None:
            # Buying happens inside the bot: the plan shows the card, and the
            # next picture from this chat is its receipt.
            try:
                plan = app.plans.get(data[len("sb:buy:"):])
            except Exception:  # noqa: BLE001 - an unknown code is a plain no
                log.warning("unknown plan in a sub-bot callback", exc_info=True)
                plan = None
            if plan is None or not plan.get("active"):
                send(
                    chat_id, "⛔️ این پلن در دسترس نیست.",
                    {"inline_keyboard": [[
                        {"text": "📦 تعرفه‌ها", "callback_data": "sb:plans"},
                    ]]},
                )
                return sent
            body, markup, armed = plan_pay_view(app, plan)
            if armed:
                arm_payment(
                    account_id, (callback.get("from") or {}).get("id"), plan
                )
            send(chat_id, body, markup)
            return sent
        if not data.startswith("sb:"):
            return sent
        button = next(
            (item for item in config["buttons"] if item["id"] == data[3:]), None
        )
        if button is not None:
            perform(chat_id, button, callback.get("from"))
        return sent

    message = update.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    text = str(message.get("text") or "").strip()
    if chat_id is None:
        return sent
    command = (
        text.split()[0].split("@")[0].lower() if text.startswith("/") else "plain"
    )
    gate_user = str((message.get("from") or {}).get("id") or "")
    if (
        gate is not None
        and config.get("require_membership", True)
        and gate_user.isdigit()
        and gate.check(gate_user, refresh=command == "/start") is False
    ):
        reply, markup = gate_reply()
        send(chat_id, reply, markup)
        return sent

    if not text:
        # A picture from a customer in a private chat: the receipt of the plan
        # they just picked. A group picture is never answered here.
        chat_type = str((message.get("chat") or {}).get("type") or "private")
        if chat_type == "private":
            handle_receipt_photo(
                app, account_id, chat_id, message, send, via=bot_username
            )
        return sent
    if command == "plain":
        # A reply-keyboard label acts as its button; any other plain text gets
        # the menu plus an honest "I did not understand" instead of re-sending
        # the whole welcome on every stray message.
        button = next(
            (
                item for item in config["buttons"]
                if item["keyboard"] == "reply" and item["label"] == text
            ),
            None,
        )
        if button is not None:
            perform(chat_id, button, message.get("from"))
            return sent
        # Free text from a customer: the same assistant flow as the manager
        # bot's customer panel (shared prompt, daily caps, support button).
        # Private chats only: a group must not be answered line by line.
        sender = message.get("from") or {}
        flow = getattr(app, "ai_support", None) if app is not None else None
        chat_type = str((message.get("chat") or {}).get("type") or "private")
        if (
            flow is not None
            and chat_type == "private"
            and not sender.get("is_bot")
            and sender.get("id") is not None
            and ai_enabled(config)
            and flow.enabled()
        ):
            call("sendChatAction", {"chat_id": chat_id, "action": "typing"})
            answer = flow.ask_for_chat(
                f"subbot:{int(account_id or 0)}:{int(sender['id'])}",
                sender["id"], chat_id, text,
            )
            send(chat_id, answer.text, answer.markup)
            return sent
        body, inline = menu_view("main")
        send(chat_id, "متوجه نشدم؛ از منوی زیر انتخاب کن.\n\n" + body, inline)
        return sent

    guide = any(str(item.get("id")) == "guide" for item in config["menus"])
    if command in {"/start", "/panel"}:
        # The official welcome ends with "pick an option below", so it carries
        # the inline menu itself; the reply keyboard follows in one message.
        send_welcome(chat_id, inline_keyboard(config, "main"))
        reply = reply_keyboard(config)
        if reply is not None:
            send(chat_id, "دکمه‌های زیر همیشه در دسترس هستند.", reply)
        return sent
    if command == "/plans":
        text, markup = plans_view(app)
        send(chat_id, text, markup)
        return sent
    if command == "/help":
        body, inline = menu_view("guide" if guide else "main")
        send(chat_id, body, inline or reply_keyboard(config))
        return sent
    if command == "/status":
        text, markup = account_status_view(app, message.get("from"))
        send(chat_id, text, markup)
        return sent
    button = next(
        (
            item for item in config["buttons"]
            if item["keyboard"] == "reply" and item["label"] == text
        ),
        None,
    )
    if button is not None:
        perform(chat_id, button, message.get("from"))
        return sent
    body, inline = menu_view("main")
    send(chat_id, body, inline)
    return sent
